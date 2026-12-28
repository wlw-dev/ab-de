//! Linux 掌机宿主。输入事件阻塞读取，不轮询焦点。应用清单只在打开 Menu 时更新。
mod input;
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
    if app.kind != "gui" {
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

fn launch(app: &Manuscript) -> io::Result<()> {
    let l = app.launch.as_ref().unwrap();
    if !missing(app).is_empty() {
        return Err(io::Error::other("缺少依赖"));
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
    }
    cmd.extend(l.argv.clone());
    // 让轻量宿主直接启动子进程，避免合成器为每次启动执行双重 fork。
    let mut child = Command::new(&cmd[0])
        .args(&cmd[1..])
        .env_remove("DISPLAY")
        .env_remove("NOTIFY_SOCKET")
        .env_remove("XDG_ACTIVATION_TOKEN")
        .env_remove("DESKTOP_STARTUP_ID")
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .spawn()?;
    thread::spawn(move || {
        let _ = child.wait();
    });
    Ok(())
}

fn focused() -> io::Result<Value> {
    Ok(ipc(json!("FocusedWindow"))?["FocusedWindow"].take())
}

fn application(catalog: &Catalog, key: &str) -> io::Result<()> {
    let w = focused()?;
    let Some(id) = w["app_id"].as_str() else {
        return Ok(());
    };
    let mut apps = catalog.apps.iter().filter(|p| {
        if p.kind == "gui" {
            p.matches.iter().any(|m| m == id)
        } else {
            id.strip_prefix("ab.") == Some(&p.id)
        }
    });
    let Some(p) = apps.next() else { return Ok(()) };
    if apps.next().is_some() {
        return Ok(());
    }
    // 焦点只能确认窗口身份。未接入应用状态时，不能猜测模式。
    let state = json!({});
    let Some(run) = p.resolve(key, &state) else {
        return Ok(());
    };
    // 只对声明该动作的窗口提交关闭请求，不能退回到当前焦点。
    if run["type"] == "app.action" && run["name"] == "window.close" {
        if let Some(id) = w["id"].as_u64()
            && focused()?["id"] == id
        {
            ipc(json!({"Action":{"CloseWindow":{"id":id}}}))?;
        }
        return Ok(());
    }
    if run["type"] != "key" {
        return Ok(());
    }
    if let Some(k @ ("Up" | "Down" | "Left" | "Right" | "Return" | "Escape" | "BackSpace" | "q")) =
        run["key"].as_str()
        && focused()?["id"] == w["id"]
    {
        let status = Command::new("wtype").args(["-k", k]).status()?;
        if !status.success() {
            return Err(io::Error::other("Wayland 按键交付失败"));
        }
    }
    Ok(())
}

fn menu(home: &Path, catalog: &Catalog, epoch: u64, tx: Sender<Event>) -> io::Result<ChildStdin> {
    let items: Vec<_> = catalog
        .apps
        .iter()
        .map(|p| {
            let l = p.launch.as_ref().unwrap();
            json!({"title":l.title,"cmd":l.argv[0],"missing":missing(p)})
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

fn main() -> io::Result<()> {
    let home = PathBuf::from(env::var_os("AB_DE_HOME").expect("AB_DE_HOME"));
    let dir = PathBuf::from(env::var_os("AB_MANUSCRIPTS").expect("AB_MANUSCRIPTS"));
    let launcher = Manuscript::read(&home.join("launcher.abm")).map_err(io::Error::other)?;
    let source = input::Source::open()?;
    let (tx, rx) = mpsc::channel();
    // 会话关闭时结束输入线程，防止下次登录后出现两个读手柄的进程。
    let mut session = UnixStream::connect(
        env::var_os("NIRI_SOCKET").ok_or_else(|| io::Error::other("缺少 NIRI_SOCKET"))?,
    )?;
    writeln!(session, "{}", json!("EventStream"))?;
    let end = tx.clone();
    thread::spawn(move || {
        let _ = io::copy(&mut session, &mut io::sink());
        let _ = end.send(Event::Stop);
    });
    tx.send(Event::Key("MENU".into(), true)).unwrap();
    if let Some(source) = source {
        input::listen(source, tx.clone());
    }
    let mut catalog = Catalog::default();
    let mut popup: Option<ChildStdin> = None;
    let mut epoch = 0;
    let mut layer = false;
    for event in rx {
        let (key, down) = match event {
            Event::Stop => break,
            Event::Choice(n, item) => {
                if n == epoch
                    && popup.take().is_some()
                    && let Some(app) = item.and_then(|i| catalog.apps.get(i))
                    && let Err(e) = launch(app)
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
        if !down {
            continue;
        }
        let result: io::Result<()> = (|| {
            match route(&key, layer) {
                Route::Launcher => {
                    if popup.is_some() {
                        popup.take();
                    } else {
                        catalog = Catalog::scan(&dir)?;
                        for (p, e) in &catalog.skipped {
                            eprintln!("跳过 {} {e}", p.display())
                        }
                        epoch += 1;
                        popup = Some(menu(&home, &catalog, epoch, tx.clone())?);
                    }
                }
                Route::Left | Route::Right => {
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
                    if let Some(pipe) = popup.as_mut() {
                        if let Some(run) = launcher.resolve(&binding, &json!({}))
                            && run["type"] == "app.action"
                            && let Some(action) = run["name"].as_str()
                        {
                            writeln!(pipe, "{action}")?
                        }
                    } else {
                        application(&catalog, &binding)?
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
    fn directory_and_buttons() {
        let catalog = Catalog::scan(Path::new("session/manuscripts")).unwrap();
        assert!(catalog.skipped.is_empty());
        assert_eq!(catalog.apps.len(), 4);
        let shell = &catalog.apps[0];
        for key in ["A", "B", "MENU"] {
            assert!(shell.resolve(key, &json!({})).is_none())
        }
        assert_eq!(
            catalog.apps[1].resolve("B", &json!({})).unwrap()["name"],
            "window.close"
        );
        let launcher = Manuscript::read(Path::new("session/launcher.abm")).unwrap();
        assert_eq!(launcher.resolve("A", &json!({})).unwrap()["name"], "open");
        assert_eq!(launcher.resolve("B", &json!({})).unwrap()["name"], "cancel");
    }
}
