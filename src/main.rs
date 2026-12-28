//! Linux 掌机宿主。输入事件阻塞读取，不轮询焦点。首次加载和打开启动器时刷新应用目录。
mod assistant;
mod capability;
mod input;
mod terminal;
mod voice;
mod workspace;
use ab_core::{Catalog, Manuscript, Route, route};
use serde_json::{Value, json};
use std::{
    env,
    io::{self, BufRead, BufReader, Write},
    os::unix::net::UnixStream,
    path::{Path, PathBuf},
    process::{ChildStdin, Command, Stdio},
    sync::mpsc::{self, Sender},
    thread,
    time::Duration,
};

enum Event {
    FormOpened(capability::Form),
    FormClosed(u32),
    Connection(UnixStream),
    Confirmed(u64, Value),
    VoiceClosed(u64),
    FocusChanged,
    Exited(u32),
    Workspace(Option<workspace::Focus>),
    Key(String, bool),
    Choice(u64, Option<usize>),
    Stop,
}

fn ipc(req: Value) -> io::Result<Value> {
    let mut sock = UnixStream::connect(
        env::var_os("NIRI_SOCKET").ok_or_else(|| io::Error::other("缺少 NIRI_SOCKET"))?,
    )?;
    sock.set_read_timeout(Some(Duration::from_millis(700)))?;
    writeln!(sock, "{req}")?;
    let mut resp = String::new();
    BufReader::new(sock).read_line(&mut resp)?;
    let mut parsed: Value = serde_json::from_str(&resp)?;
    if let Some(e) = parsed.get("Err") {
        return Err(io::Error::other(e.to_string()));
    }
    Ok(parsed["Ok"].take())
}

fn missing(app: &Manuscript) -> Vec<String> {
    let l = app.launch.as_ref().unwrap();
    let paths = env::var_os("PATH").unwrap_or_default();
    use std::os::unix::fs::PermissionsExt;
    let mut req = l.requires.clone();
    if matches!(app.kind.as_str(), "tui" | "cli") {
        req.push("foot".into())
    }
    req.retain(|s| {
        !env::split_paths(&paths).any(|p| {
            p.join(s)
                .metadata()
                .is_ok_and(|m| m.is_file() && m.permissions().mode() & 0o111 != 0)
        })
    });
    req
}

fn launch(
    app: &Manuscript,
    catalog: &Catalog,
    terminals: &mut terminal::Terminals,
    tx: Sender<Event>,
) -> io::Result<()> {
    let l = app.launch.as_ref().unwrap();
    if terminals.generation.is_some() && !terminals.trusted(app) {
        return Err(io::Error::other("已安装的描述发生变化，请重新审核"));
    }
    if !missing(app).is_empty() {
        return Err(io::Error::other("缺少依赖"));
    }
    if app.kind == "virtual" {
        return capability::form(app, catalog, tx);
    }
    let mut cmd = Vec::new();
    if app.kind != "gui" {
        cmd.extend([
            "foot".into(),
            format!("--app-id=ab.{}", app.id),
            format!("--title={}", l.title),
        ]);
        if app.kind == "cli" {
            cmd.push("--hold".into())
        }
        cmd.push("--".into());
        cmd.push(
            env::current_exe()?
                .into_os_string()
                .into_string()
                .map_err(|_| io::Error::other("宿主路径不是 UTF-8"))?,
        );
        cmd.push("--terminal".into());
    }
    cmd.extend(l.argv.clone());
    // 让轻量宿主直接启动子进程，避免合成器为每次启动执行双重 fork。
    let mut child = Command::new(&cmd[0]);
    child.env_remove("AB_BRIDGE_ROOT");
    if let Some(root) = &terminals.generation
        && terminals.trusted(app)
        && terminals.policy["packages"]
            .as_object()
            .is_some_and(|p| !p.is_empty())
        && app.kind != "gui"
    {
        child.env("AB_BRIDGE_ROOT", root);
    }
    let mut child = child
        .args(&cmd[1..])
        .env_remove("DISPLAY")
        .env_remove("NOTIFY_SOCKET")
        .env_remove("XDG_ACTIVATION_TOKEN")
        .env_remove("DESKTOP_STARTUP_ID")
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .spawn()?;
    let pid = child.id();
    if app.kind != "gui" {
        terminals.track(pid, &app.id);
    }
    thread::spawn(move || {
        let _ = child.wait();
        let _ = tx.send(Event::Exited(pid));
    });
    Ok(())
}

fn focused() -> io::Result<Value> {
    Ok(ipc(json!("FocusedWindow"))?["FocusedWindow"].take())
}

/// 同一解析入口服务动作与按需上下文。普通按键不构造说明文本。
fn application(
    catalog: &Catalog,
    terminals: &mut terminal::Terminals,
    key: Option<&str>,
) -> io::Result<Value> {
    let w = focused()?;
    let (Some(id), Some(app_id)) = (w["id"].as_u64(), w["app_id"].as_str()) else {
        return Ok(Value::Null);
    };
    let target = terminals.target(&w);
    let app = if let Some(t) = &target {
        catalog.terminal(&t.executable)
    } else if terminals.owns(&w) {
        None
    } else {
        let mut gui = catalog
            .apps
            .iter()
            .filter(|p| p.kind == "gui" && p.matches.iter().any(|m| m == app_id));
        gui.next().filter(|_| gui.next().is_none())
    };
    let Some(app) = app else {
        return Ok(Value::Null);
    };
    if app.definition.is_some()
        && let Some(key) = key
    {
        if let Some(name) = app.bound(key) {
            let now = focused()?;
            if now["id"] == id
                && now["app_id"] == app_id
                && now["pid"] == w["pid"]
                && terminals.target(&now) == target
            {
                capability::manual(app, name, terminals, target.as_ref(), &now)?;
            }
        }
        return Ok(Value::Null);
    }
    let state = target
        .as_ref()
        .map(|t| capability::state(app, terminals, t))
        .unwrap_or_else(|| json!({}));
    let run = key.and_then(|key| app.resolve(key, &state));
    if key.is_some() && run.is_none() {
        return Ok(Value::Null);
    }
    let now = focused()?;
    if now["id"] != id
        || now["app_id"] != app_id
        || now["pid"] != w["pid"]
        || terminals.target(&now) != target
    {
        return Ok(Value::Null);
    }
    let Some(run) = run else {
        let mut visible = app.context(&state);
        visible["actions"]
            .as_object_mut()
            .unwrap()
            .retain(|name, _| {
                target
                    .as_ref()
                    .is_some_and(|t| capability::agent_allowed(app, terminals, t, name))
            });
        visible["parameters"] = json!({});
        visible["title"] = json!(app.launch.as_ref().map(|x| &x.title).unwrap_or(&app.id));
        visible["writable"] = json!(capability::writable(
            app,
            terminals,
            target.as_ref(),
            &state
        ));
        return Ok(visible);
    };
    let action = run["name"].as_str().unwrap_or("");
    let k = run["key"].as_str().unwrap_or("");
    let kind = run["type"].as_str().unwrap_or("");
    let key = match (kind, action, k) {
        ("app.action", "window.close", _)
            if target.as_ref().is_none_or(|t| t.standalone(&app.id, &now)) =>
        {
            ipc(json!({"Action":{"CloseWindow":{"id":id}}}))?;
            return Ok(Value::Null);
        }
        ("key", _, "Up" | "Down" | "Left" | "Right" | "Return" | "Escape" | "BackSpace" | "q") => k,
        _ => return Ok(Value::Null),
    };
    terminals.send_key(target.as_ref(), &now, key)?;
    Ok(Value::Null)
}

fn menu(home: &Path, catalog: &Catalog, epoch: u64, tx: Sender<Event>) -> io::Result<ChildStdin> {
    let items: Vec<_> = catalog
        .apps
        .iter()
        .map(|p| {
            let l = p.launch.as_ref().unwrap();
            json!({"title":l.title,"cmd":l.argv.first().map(String::as_str).unwrap_or("表单"),"missing":missing(p)})
        })
        .collect();
    let mut child = Command::new("python3")
        .arg(home.join("launcher.py"))
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()?;
    let mut stdin = child.stdin.take().unwrap();
    thread::spawn(move || {
        let choice = child
            .wait_with_output()
            .ok()
            .filter(|o| o.status.success())
            .and_then(|o| {
                String::from_utf8(o.stdout)
                    .ok()?
                    .trim()
                    .parse::<usize>()
                    .ok()
            });
        let _ = tx.send(Event::Choice(epoch, choice));
    });
    writeln!(stdin, "{}", json!(items))?;
    Ok(stdin)
}

fn load_catalog(dir: &Path) -> Catalog {
    let catalog = Catalog::scan(dir).unwrap_or_else(|e| {
        eprintln!("无法读取应用目录 {} {e}", dir.display());
        Catalog::default()
    });
    for (p, e) in &catalog.skipped {
        eprintln!("跳过 {} {e}", p.display());
    }
    catalog
}

fn overlay(form: &Option<capability::Form>, menu: &Option<ChildStdin>) -> Option<Value> {
    form.as_ref()
        .map(|f| f.context.clone())
        .or_else(|| menu.as_ref().map(|_| json!({"app":"launcher"})))
}

fn main() -> io::Result<()> {
    match env::args_os()
        .nth(1)
        .and_then(|s| s.into_string().ok())
        .as_deref()
    {
        Some("--install") => {
            use std::os::unix::process::CommandExt;
            let home = env::var_os("AB_DE_HOME")
                .map(PathBuf::from)
                .unwrap_or_else(|| {
                    PathBuf::from(env::var_os("HOME").unwrap()).join(".local/share/ab-de")
                });
            return Err(Command::new("/usr/bin/python3")
                .arg("-I")
                .arg(home.join("install.py"))
                .args(env::args_os().skip(2))
                .env("AB_INSTALL_HOST", env::current_exe()?)
                .exec());
        }
        Some("--inspect") => {
            let m = Manuscript::read(Path::new(
                &env::args_os()
                    .nth(2)
                    .ok_or_else(|| io::Error::other("缺少文件"))?,
            ))
            .map_err(io::Error::other)?;
            let commands: Vec<_> = m
                .definition
                .iter()
                .flat_map(|d| d["actions"].as_object().unwrap().values())
                .filter(|a| {
                    a["run"]["executor"] == "ab.bridge@1" && a["run"]["method"] == "terminal.exec"
                })
                .map(|a| &a["run"]["program"])
                .collect();
            println!(
                "{}",
                json!({"id":m.id,"commands":commands,"requires":m.launch.as_ref().map(|l|l.requires.clone()).unwrap_or_default(),"digest":m.source_digest,"bridges":m.definition.as_ref().and_then(|d|d.get("bridges")).cloned().unwrap_or(json!([]))})
            );
            return Ok(());
        }
        Some("--check-dir") => {
            let c = Catalog::scan(Path::new(
                &env::args_os()
                    .nth(2)
                    .ok_or_else(|| io::Error::other("缺少目录"))?,
            ))?;
            if !c.skipped.is_empty() {
                return Err(io::Error::other(format!("{:?}", c.skipped)));
            }
            println!("{}", c.bridge_plan().map_err(io::Error::other)?);
            return Ok(());
        }
        Some("--bridge-ready") => return terminal::ready(),
        Some("--terminal") => return terminal::exec(),
        Some("--ask") => return assistant::ask(),
        Some("--context") => return terminal::context(),
        Some("--readline") => return terminal::read_text(),
        Some("--settings") => {
            use std::os::unix::process::CommandExt;
            let home = PathBuf::from(
                env::var_os("AB_DE_HOME").ok_or_else(|| io::Error::other("缺少 AB_DE_HOME"))?,
            );
            return Err(Command::new("python3").arg(home.join("settings.py")).exec());
        }
        _ => {}
    }
    let home = PathBuf::from(env::var_os("AB_DE_HOME").expect("AB_DE_HOME"));
    let dir = PathBuf::from(env::var_os("AB_MANUSCRIPTS").expect("AB_MANUSCRIPTS"));
    let launcher = Manuscript::read(&home.join("launcher.abm")).map_err(io::Error::other)?;
    let source = input::Source::open()?;
    let (tx, rx) = mpsc::channel();
    // 会话关闭时结束输入线程，防止下次登录后出现两个读手柄的进程。
    let session = UnixStream::connect(
        env::var_os("NIRI_SOCKET").ok_or_else(|| io::Error::other("缺少 NIRI_SOCKET"))?,
    )?;
    let mut terminals = terminal::Terminals::listen(tx.clone())?;
    let dir = terminals
        .generation
        .as_ref()
        .map_or(dir, |g| g.join("apps"));
    workspace::subscribe(session, tx.clone())?;
    if let Some(source) = source {
        input::listen(source, tx.clone());
    }
    let mut catalog = Catalog::default();
    let mut initial = true;
    let mut popup: Option<ChildStdin> = None;
    let mut epoch = 0;
    let mut layer = false;
    let mut voice: Option<voice::Voice> = None;
    let mut voice_id = 0;
    let mut held = false;
    let mut form: Option<capability::Form> = None;
    for event in rx {
        let (key, down) = match event {
            Event::Stop => break,
            Event::FormOpened(open) => {
                voice.take();
                form = Some(open);
                continue;
            }
            Event::FormClosed(pid) => {
                if form.as_ref().is_some_and(|f| f.pid == pid) {
                    voice.take();
                    form.take();
                    let _ = tx.send(Event::Key("MENU".into(), true));
                }
                continue;
            }
            Event::FocusChanged => {
                terminals.invalidate();
                // 即使用户切走后又切回来，也不交付上一次的语音结果。
                voice.take();
                continue;
            }
            Event::VoiceClosed(id) => {
                if id == voice_id {
                    voice.take();
                }
                continue;
            }
            Event::Confirmed(id, plan) => {
                if let Some(v) = voice.as_mut().filter(|v| v.id == id) {
                    if v.feedback(&plan) {
                        if plan["kind"] != "pending" {
                            voice.take();
                        }
                        continue;
                    }
                    let result = v.apply(
                        &plan,
                        &catalog,
                        &mut terminals,
                        overlay(&form, &popup),
                        tx.clone(),
                    );
                    let ok = result.is_ok();
                    v.report(result);
                    if ok || v.is_text() {
                        if ok && plan["kind"] == "open" {
                            popup.take();
                        }
                        voice.take();
                    }
                }
                continue;
            }
            Event::Exited(pid) => {
                terminals.remove(pid);
                continue;
            }
            Event::Connection(stream) => {
                match terminals.receive(stream) {
                    Ok(Some(terminal::Query::Ask(mut client))) => {
                        if env::var("AB_LOCAL_AGENT").as_deref() != Ok("1")
                            || voice.is_some()
                            || held
                        {
                            client
                                .send(&json!({"kind":"error","value":"文字助手未启用或正在使用"}));
                            continue;
                        }
                        voice_id += 1;
                        match voice::Voice::start(
                            &home,
                            &catalog,
                            &mut terminals,
                            overlay(&form, &popup),
                            voice::Request::Text(client),
                            voice_id,
                            tx.clone(),
                        ) {
                            Ok(v) => voice = Some(v),
                            Err(e) => eprintln!("文字助手启动失败 {e}"),
                        }
                    }
                    Ok(Some(terminal::Query::Context(mut client))) => {
                        let value = if let Some(f) = &form {
                            f.context.clone()
                        } else if popup.is_some() {
                            launcher.context(&json!({}))
                        } else {
                            application(&catalog, &mut terminals, None).unwrap_or(Value::Null)
                        };
                        let _ = writeln!(client, "{value}");
                    }
                    Ok(None) => {}
                    Err(e) => eprintln!("终端连接失败 {e}"),
                }
                continue;
            }
            Event::Workspace(focus) => {
                form.take();
                voice.take();
                // 跨工作区的旧选择失效。最后一个窗口关闭时仅打开一次，允许用户主动收起。
                popup.take();
                let show = focus.is_some_and(|ws| ws.empty);
                if initial && !show {
                    catalog = load_catalog(&dir);
                }
                initial = false;
                if !show {
                    continue;
                }
                ("MENU".into(), true)
            }
            Event::Choice(n, item) => {
                if n == epoch && popup.is_some() {
                    voice.take();
                }
                if n == epoch
                    && popup.take().is_some()
                    && let Some(app) = item.and_then(|i| catalog.apps.get(i))
                    && let Err(e) = launch(app, &catalog, &mut terminals, tx.clone())
                {
                    eprintln!("{e}")
                }
                continue;
            }
            Event::Key(k, d) => (k, d),
        };
        if key == "LT" {
            layer = down;
            continue;
        }
        if key == "RT" {
            if down == held {
                continue;
            }
            held = down;
            if !down {
                if let Some(v) = &mut voice {
                    v.release();
                }
                continue;
            }
        }
        if !down {
            continue;
        }
        let result: io::Result<()> = (|| {
            if let Some(v) = &mut voice {
                match key.as_str() {
                    "A" => {
                        v.accept();
                        return Ok(());
                    }
                    "B" => {
                        voice.take();
                        return Ok(());
                    }
                    "MENU" | "LB" | "RB" | "RT" => {
                        voice.take();
                    }
                    _ if v.is_text() => {
                        // 手动操作立刻接管。取消后把这次按键交回原应用。
                        voice.take();
                    }
                    _ => return Ok(()),
                }
            }
            match route(&key, layer) {
                mode @ (Route::Agent | Route::Dictate) => {
                    voice_id += 1;
                    voice = Some(voice::Voice::start(
                        &home,
                        &catalog,
                        &mut terminals,
                        overlay(&form, &popup),
                        voice::Request::Speech(matches!(mode, Route::Agent)),
                        voice_id,
                        tx.clone(),
                    )?);
                }
                Route::Launcher => {
                    terminals.invalidate();
                    form.take();
                    if popup.is_some() {
                        popup.take();
                    } else {
                        catalog = load_catalog(&dir);
                        epoch += 1;
                        popup = Some(menu(&home, &catalog, epoch, tx.clone())?);
                    }
                }
                Route::Left | Route::Right => {
                    form.take();
                    popup.take();
                    let action = if key == "LB" {
                        "FocusColumnLeft"
                    } else {
                        "FocusColumnRight"
                    };
                    ipc(json!({"Action":{(action):{}}}))?;
                }
                Route::Application => {
                    let binding = if layer { format!("fn:{key}") } else { key };
                    if let Some(f) = form.as_mut() {
                        if f.keys.try_send(binding).is_err() {
                            form.take();
                        }
                    } else if let Some(pipe) = popup.as_mut() {
                        if let Some(run) = launcher.resolve(&binding, &json!({}))
                            && run["type"] == "app.action"
                            && let Some(action) = run["name"].as_str()
                        {
                            writeln!(pipe, "{action}")?
                        }
                    } else {
                        application(&catalog, &mut terminals, Some(&binding))?;
                    }
                }
                _ => {}
            }
            Ok(())
        })();
        if let Err(e) = result {
            eprintln!("{e}")
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn virtual_dependencies_are_not_executed() {
        let app=Manuscript::parse("---\nversion: 2\nid: mini\nrevision: 1\nkind: application\ninterface: virtual\nlaunch: {title: 测试, requires: [ab-no-such-provider-759]}\nactions: {}\nbindings: []\n---\n").unwrap();
        assert_eq!(missing(&app), vec!["ab-no-such-provider-759"]);
        assert!(app.launch.as_ref().unwrap().argv.is_empty());
    }
    #[test]
    fn directory_and_buttons() {
        let catalog = Catalog::scan(Path::new("session/manuscripts")).unwrap();
        assert!(catalog.skipped.is_empty());
        assert_eq!(catalog.apps.len(), 7);
        let shell = &catalog.apps[0];
        for key in ["A", "B", "MENU"] {
            assert!(shell.resolve(key, &json!({})).is_none())
        }
        assert_eq!(
            catalog.apps[1].resolve("B", &json!({})).unwrap()["key"],
            "F10"
        );
        let launcher = Manuscript::read(Path::new("session/launcher.abm")).unwrap();
        assert_eq!(launcher.resolve("A", &json!({})).unwrap()["name"], "open");
        assert_eq!(launcher.resolve("B", &json!({})).unwrap()["name"], "cancel");
    }
}
