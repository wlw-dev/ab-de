//! Linux 掌机宿主。输入事件阻塞读取，不轮询焦点。首次加载和打开启动器时刷新应用目录。
mod assistant;
mod capability;
mod creation;
mod directory;
mod input;
mod panel;
mod terminal;
mod voice;
mod workspace;
use ab_core::{Catalog, Recipe, Route, route};
use serde_json::{Value, json};
use std::{
    env,
    io::{self, BufRead, BufReader, Read, Write},
    os::{fd::OwnedFd, unix::net::UnixStream},
    path::{Path, PathBuf},
    process::{ChildStdin, Command, Stdio},
    sync::Arc,
    sync::mpsc::{self, Sender},
    thread,
    time::Duration,
};

enum Event {
    OpenPanel,
    PanelClosed(u64, Value),
    FormOpened(capability::Form),
    FormClosed(u32),
    Connection(UnixStream),
    Confirmed(u64, Value),
    VoiceClosed(u64),
    FocusChanged(Option<u64>),
    Exited(u32),
    Workspace(Option<workspace::Focus>),
    Key(String, bool),
    Choice(u64, String),
    Activate(u64, Sender<bool>),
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

fn missing(app: &Recipe) -> Vec<String> {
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

/// 只给新启动的 foot 传入两个已校验的读数区颜色，保留用户的字体和快捷键。
fn terminal_colors() -> Option<[String; 2]> {
    let state = PathBuf::from(env::var_os("AB_MOTION_DIR")?).join("state");
    let config: Value = serde_json::from_slice(&std::fs::read(state).ok()?).ok()?;
    let colors: [String; 2] = serde_json::from_value(config.get("terminal")?.clone()).ok()?;
    colors
        .iter()
        .all(|c| c.len() == 6 && c.bytes().all(|b| b.is_ascii_hexdigit()))
        .then_some(colors)
}

fn launch(
    app: &Recipe,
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
        if let Some([bg, fg]) = terminal_colors() {
            cmd.extend([
                format!("--override=colors.background={bg}"),
                format!("--override=colors.foreground={fg}"),
            ]);
        }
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
    application_at(catalog, terminals, key, focused()?)
}

fn matching<'a>(
    catalog: &'a Catalog,
    terminals: &terminal::Terminals,
    w: &Value,
    target: Option<&terminal::Target>,
) -> Option<&'a Recipe> {
    w["id"].as_u64()?;
    let app_id = w["app_id"].as_str()?;
    if let Some(t) = target {
        catalog.terminal(&t.executable)
    } else if terminals.owns(w) {
        None
    } else {
        directory::gui(catalog, app_id)
    }
}

fn legacy_key(run: &Value) -> Option<&str> {
    run["key"].as_str().filter(|key| {
        run["type"] == "key"
            && matches!(
                *key,
                "Up" | "Down" | "Left" | "Right" | "Return" | "Escape" | "BackSpace" | "q"
            )
    })
}

fn application_at(
    catalog: &Catalog,
    terminals: &mut terminal::Terminals,
    key: Option<&str>,
    w: Value,
) -> io::Result<Value> {
    let (Some(id), Some(app_id)) = (w["id"].as_u64(), w["app_id"].as_str()) else {
        return Ok(Value::Null);
    };
    let target = terminals.target(&w);
    let app = matching(catalog, terminals, &w, target.as_ref());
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
    let kind = run["type"].as_str().unwrap_or("");
    let key = match (kind, action) {
        ("app.action", "window.close")
            if target.as_ref().is_none_or(|t| t.standalone(&app.id, &now)) =>
        {
            ipc(json!({"Action":{"CloseWindow":{"id":id}}}))?;
            return Ok(Value::Null);
        }
        _ => match legacy_key(run) {
            Some(k) => k,
            None => return Ok(Value::Null),
        },
    };
    terminals.send_key(target.as_ref(), &now, key)?;
    Ok(Value::Null)
}

fn menu(
    home: &Path,
    catalog: &Arc<Catalog>,
    epoch: u64,
    tx: Sender<Event>,
    selected: Option<&str>,
    compose: bool,
) -> io::Result<ChildStdin> {
    let items: Vec<_> = catalog
        .apps
        .iter()
        .map(|p| {
            let l = p.launch.as_ref().unwrap();
            json!({
                "id": p.id, "title": l.title, "kind": p.kind,
                "cmd": l.argv.first().map(String::as_str).unwrap_or("表单"),
                "missing": missing(p),
            })
        })
        .collect();
    let (socket, peer) = UnixStream::pair()?;
    let catalog = Arc::clone(catalog);
    let mut child = Command::new("python3")
        .arg(home.join("launcher.py"))
        .env("AB_MENU_DIRECTORY", "1")
        .env("AB_MENU_ACTIONS", "1")
        .env("AB_MENU_SELECTION", selected.unwrap_or_default())
        .env("AB_MENU_COMPOSE", if compose { "1" } else { "0" })
        .stdin(Stdio::piped())
        .stdout(Stdio::from(OwnedFd::from(peer)))
        .spawn()?;
    let mut stdin = child.stdin.take().unwrap();
    thread::spawn(move || {
        let choice = directory::serve(socket, &catalog, epoch, &tx).unwrap_or_default();
        let choice = if child.wait().is_ok_and(|s| s.success()) {
            choice
        } else {
            String::new()
        };
        let _ = tx.send(Event::Choice(epoch, choice));
    });
    writeln!(stdin, "{}", json!(items))?;
    Ok(stdin)
}

fn load_catalog(dir: &Path, terms: &terminal::Terminals) -> Arc<Catalog> {
    let mut catalog = Catalog::scan(dir).unwrap_or_else(|e| {
        eprintln!("无法读取应用目录 {} {e}", dir.display());
        Catalog::default()
    });
    for (p, e) in &catalog.skipped {
        eprintln!("跳过 {} {e}", p.display());
    }
    if terms.generation.is_some() {
        catalog.apps.retain(|p| terms.trusted(p));
        catalog.descriptions.retain(|p| terms.trusted(p));
    }
    Arc::new(catalog)
}

fn overlay(form: &Option<capability::Form>, menu: &Option<ChildStdin>) -> Option<Value> {
    form.as_ref()
        .map(|f| f.context.clone())
        .or_else(|| menu.as_ref().map(|_| json!({"app":"launcher"})))
}

/// 只请求切换界面。等宿主读完标记后关闭，避免已断开的本地套接字无法设置超时。
fn toggle(tag: u8) -> io::Result<()> {
    let mut stream = UnixStream::connect(terminal::address()?)?;
    stream.set_read_timeout(Some(Duration::from_secs(2)))?;
    stream.write_all(&[tag])?;
    stream.read(&mut [0]).map(|_| ())
}

fn data_root() -> Option<PathBuf> {
    env::var_os("AB_DE_DATA")
        .or_else(|| env::var_os("AB_DE_HOME"))
        .map(PathBuf::from)
}

fn main() -> io::Result<()> {
    match env::args_os()
        .nth(1)
        .and_then(|s| s.into_string().ok())
        .as_deref()
    {
        Some("--draft") => return creation::preview(),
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
            let m = Recipe::read(Path::new(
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
        // 只允许切换面板或菜单，不接受动作和确认。
        Some("--actions") => return toggle(b'K'),
        Some("--menu") => return toggle(b'M'),
        Some("--readline") => return terminal::read_text(),
        Some("--settings") => {
            use std::os::unix::process::CommandExt;
            let home = PathBuf::from(
                env::var_os("AB_DE_HOME").ok_or_else(|| io::Error::other("缺少 AB_DE_HOME"))?,
            );
            return Err(Command::new("python3")
                .arg(home.join("settings.py"))
                .env("AB_DE_VERSION", env!("CARGO_PKG_VERSION"))
                .exec());
        }
        _ => {}
    }
    let home = PathBuf::from(env::var_os("AB_DE_HOME").expect("AB_DE_HOME"));
    let dir = PathBuf::from(env::var_os("AB_RECIPES").expect("AB_RECIPES"));
    let launcher = Recipe::read(&home.join("launcher.abr")).map_err(io::Error::other)?;
    let source = input::Source::open()?;
    let (tx, rx) = mpsc::channel();
    // 会话关闭时结束输入线程，防止下次登录后出现两个读手柄的进程。
    let session = UnixStream::connect(
        env::var_os("NIRI_SOCKET").ok_or_else(|| io::Error::other("缺少 NIRI_SOCKET"))?,
    )?;
    let mut terminals = terminal::Terminals::listen(tx.clone())?;
    let mut dir = terminals
        .generation
        .as_ref()
        .map_or(dir, |g| g.join("apps"));
    workspace::subscribe(session, tx.clone())?;
    // niri 已分配 Wayland 套接字。只向本次登录的激活服务传显示变量。
    if env::var_os("AB_DE_LOGIN").is_some() {
        thread::spawn(|| {
            let _ = Command::new("dbus-update-activation-environment")
                .args([
                    "--systemd",
                    "WAYLAND_DISPLAY",
                    "XDG_CURRENT_DESKTOP",
                    "XDG_SESSION_TYPE",
                    "XDG_SESSION_DESKTOP",
                ])
                .stdin(Stdio::null())
                .status();
        });
    }
    if let Some(source) = source {
        input::listen(source, tx.clone());
    }
    let mut catalog = Arc::new(Catalog::default());
    let mut initial = true;
    let mut popup: Option<ChildStdin> = None;
    let mut epoch = 0;
    let mut selected = None;
    let mut layer = false;
    let mut tap = false;
    let mut panel: Option<panel::Panel> = None;
    let mut voice: Option<voice::Voice> = None;
    let mut voice_id = 0;
    let mut held = false;
    let mut form: Option<capability::Form> = None;
    for event in rx {
        // 松开单独的 LT 时同步切入面板，后面已排队的按键不能漏给底层应用。
        let event = match event {
            Event::Key(k, down) if k == "LT" => {
                if down && !layer {
                    tap = voice.is_none() && !held && form.is_none() && popup.is_none();
                }
                let toggle = !down && layer && std::mem::take(&mut tap);
                layer = down;
                if !toggle {
                    continue;
                }
                Event::OpenPanel
            }
            other => other,
        };
        let (key, down) = match event {
            Event::Stop => break,
            Event::OpenPanel => {
                if panel.take().is_none()
                    && popup.is_none()
                    && form.is_none()
                    && voice.is_none()
                    && !held
                {
                    epoch += 1;
                    match panel::Panel::open(&home, &catalog, &mut terminals, epoch, tx.clone()) {
                        Ok(open) => panel = Some(open),
                        Err(e) => eprintln!("无法显示应用动作 {e}"),
                    }
                }
                continue;
            }
            Event::PanelClosed(id, choice) => {
                if panel.as_ref().is_some_and(|p| p.id == id)
                    && let Err(e) = panel
                        .take()
                        .unwrap()
                        .finish(choice, &catalog, &mut terminals)
                {
                    eprintln!("{e}");
                }
                continue;
            }
            Event::FormOpened(open) => {
                panel.take();
                tap = false;
                voice.take();
                selected = open.context["app"].as_str().map(str::to_string);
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
            Event::FocusChanged(id) => {
                // 独占键盘的图层会暂时产生空焦点，随后恢复原窗口。切到其他窗口立即丢弃。
                if let Some(id) = id
                    && panel.as_ref().is_some_and(|p| !p.owns(id))
                {
                    panel.take();
                }
                tap = false;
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
                    match plan["kind"].as_str() {
                        Some("released") => {
                            v.release();
                            continue;
                        }
                        Some("confirm") => {
                            v.accept();
                            continue;
                        }
                        Some("cancel") => {
                            voice.take();
                            continue;
                        }
                        _ => {}
                    }
                    if v.feedback(&plan) {
                        if plan["kind"] != "pending" {
                            voice.take();
                        }
                        continue;
                    }
                    if plan["kind"] == "create" {
                        let mut installed = false;
                        let result = (|| -> io::Result<()> {
                            if form.is_some() {
                                return Err(io::Error::other("请先关闭当前表单"));
                            }
                            v.validate_creation(
                                &plan,
                                &catalog,
                                &mut terminals,
                                overlay(&form, &popup),
                            )?;
                            let (refreshed, updated) = creation::install(&plan, &mut terminals)?;
                            installed = true;
                            dir = refreshed;
                            catalog = Arc::new(updated);
                            popup.take();
                            let app = catalog
                                .apps
                                .iter()
                                .find(|a| a.id == plan["value"])
                                .ok_or_else(|| io::Error::other("未发现已安装入口"))?;
                            launch(app, &catalog, &mut terminals, tx.clone())
                        })();
                        if let Err(e) = &result {
                            eprintln!("创建应用未完成 {e}")
                        }
                        v.created(result.is_ok(), installed);
                        if result.is_ok() || v.is_text() {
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
                    Ok(Some(terminal::Query::Audio(agent, stream))) => {
                        if voice.is_some() || held || panel.is_some() {
                            continue;
                        }
                        voice_id += 1;
                        match voice::Voice::start(
                            &home,
                            &catalog,
                            &mut terminals,
                            overlay(&form, &popup),
                            voice::Request::Audio(agent, stream),
                            voice_id,
                            tx.clone(),
                        ) {
                            Ok(v) => voice = Some(v),
                            Err(e) => eprintln!("音频输入不可用 {e}"),
                        }
                    }
                    Ok(Some(terminal::Query::Actions)) => {
                        let _ = tx.send(Event::OpenPanel);
                    }
                    Ok(Some(terminal::Query::Menu)) => {
                        let _ = tx.send(Event::Key("MENU".into(), true));
                    }
                    Ok(Some(terminal::Query::Ask(mut client))) => {
                        // 系统可强制禁用。用户偏好由请求进程在读取模型密钥前核对。
                        if env::var("AB_LOCAL_AGENT").as_deref() == Ok("0")
                            || voice.is_some()
                            || panel.is_some()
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
                        } else if panel.is_some() {
                            Value::Null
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
                panel.take();
                tap = false;
                // 模态任务由表单自己的退出或取消流程收尾。
                if form.is_some() {
                    voice.take();
                    continue;
                }
                voice.take();
                // 跨工作区的旧选择失效。最后一个窗口关闭时仅打开一次，允许用户主动收起。
                popup.take();
                let show = focus.is_some_and(|ws| ws.empty);
                if initial && !show {
                    catalog = load_catalog(&dir, &terminals);
                }
                initial = false;
                if !show {
                    continue;
                }
                ("MENU".into(), true)
            }
            Event::Activate(n, reply) => {
                let _ =
                    reply.send(n == epoch && popup.is_some() && form.is_none() && voice.is_none());
                continue;
            }
            Event::Choice(n, item) => {
                if n != epoch || popup.take().is_none() {
                    continue;
                }
                voice.take();
                let choice = item.trim();
                if choice == "actions" {
                    let _ = tx.send(Event::OpenPanel);
                    continue;
                }
                if choice == "compose" {
                    voice_id += 1;
                    match voice::Voice::start(
                        &home,
                        &catalog,
                        &mut terminals,
                        None,
                        voice::Request::Compose,
                        voice_id,
                        tx.clone(),
                    ) {
                        Ok(v) => voice = Some(v),
                        Err(e) => eprintln!("无法打开创作面板 {e}"),
                    }
                } else {
                    // 旧版启动器返回位置。新版使用稳定 ID，避免新增应用改变排序。
                    let app = if let Some(id) = choice.strip_prefix("id:") {
                        catalog.apps.iter().find(|a| a.id == id)
                    } else {
                        choice
                            .parse::<usize>()
                            .ok()
                            .and_then(|i| catalog.apps.get(i))
                    };
                    if let Some(app) = app
                        && let Err(e) = launch(app, &catalog, &mut terminals, tx.clone())
                    {
                        eprintln!("{e}")
                    }
                }
                continue;
            }
            Event::Key(k, d) => (k, d),
        };
        if down {
            tap = false;
            if let Some(p) = &mut panel {
                if matches!(key.as_str(), "MENU" | "LB" | "RB" | "RT") {
                    panel.take();
                } else {
                    // 进程退出后由 PanelClosed 消费唯一回执，避免后续按键抹掉已确认的选择。
                    let _ = p.key(&key);
                    continue;
                }
            }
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
                if v.navigate(&key) {
                    return Ok(());
                }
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
            if let Some(f) = form.as_ref()
                && matches!(key.as_str(), "MENU" | "LB" | "RB")
            {
                let _ = f.keys.try_send("LEAVE".into());
                return Ok(());
            }
            match route(&key, layer) {
                // 模态界面拥有返回键。组合键不得关闭它遮住的窗口。
                Route::CloseWindow => {
                    if let Some(f) = &form {
                        let _ = f.keys.try_send("B".into());
                    } else if let Some(pipe) = &mut popup {
                        writeln!(pipe, "cancel")?;
                    } else if !held {
                        epoch += 1;
                        panel = panel::Panel::close_window(
                            &home,
                            &catalog,
                            &terminals,
                            epoch,
                            tx.clone(),
                        )?;
                    }
                }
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
                        catalog = load_catalog(&dir, &terminals);
                        epoch += 1;
                        let compose = creation::library(&catalog, &terminals)
                            .as_object()
                            .is_some_and(|items| !items.is_empty());
                        popup = Some(menu(
                            &home,
                            &catalog,
                            epoch,
                            tx.clone(),
                            selected.take().as_deref(),
                            compose,
                        )?);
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
                        let _ = f.keys.try_send(binding);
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
        let app=Recipe::parse("---\nversion: 2\nid: mini\nrevision: 1\nkind: application\ninterface: virtual\nlaunch: {title: 测试, requires: [ab-no-such-provider-759]}\nactions: {}\nbindings: []\n---\n").unwrap();
        assert_eq!(missing(&app), vec!["ab-no-such-provider-759"]);
        assert!(app.launch.as_ref().unwrap().argv.is_empty());
    }
    #[test]
    fn directory_and_buttons() {
        let catalog = Catalog::scan(Path::new("session/recipes")).unwrap();
        assert!(catalog.skipped.is_empty());
        assert_eq!(catalog.apps.len(), 8);
        let shell = &catalog.apps[0];
        for key in ["A", "B", "MENU"] {
            assert!(shell.resolve(key, &json!({})).is_none())
        }
        assert_eq!(
            catalog.apps[1].resolve("B", &json!({})).unwrap()["key"],
            "F10"
        );
        let launcher = Recipe::read(Path::new("session/launcher.abr")).unwrap();
        assert_eq!(launcher.resolve("A", &json!({})).unwrap()["name"], "open");
        assert_eq!(launcher.resolve("B", &json!({})).unwrap()["name"], "cancel");
    }
}
