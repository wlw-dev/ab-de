//! 语音与文字共用焦点快照和确认浮层。助手进程不持有执行通道。
use super::{Event, application, assistant::Client, focused, launch, missing, terminal};
use ab_core::Catalog;
use serde_json::{Value, json};
use std::{
    io::{self, BufRead, BufReader, Write},
    os::{
        fd::AsRawFd,
        unix::{net::UnixStream, process::CommandExt},
    },
    path::Path,
    process::{ChildStdin, Command, Stdio},
    sync::mpsc::Sender,
    thread,
};

#[derive(PartialEq)]
struct Snapshot {
    window: Value,
    target: Option<terminal::Target>,
    context: Value,
    writable: bool,
}

fn stale() -> io::Error {
    io::Error::other("操作已失效")
}

impl Snapshot {
    fn read(
        catalog: &Catalog,
        terms: &mut terminal::Terminals,
        menu: Option<Value>,
    ) -> io::Result<Self> {
        if let Some(context) = menu {
            return Ok(Self {
                window: Value::Null,
                target: None,
                context,
                writable: false,
            });
        }
        let w = focused()?;
        let target = terms.target(&w);
        let context = application(catalog, terms, None)?;
        let now = focused()?;
        let identity = |v: &Value| json!([v["id"], v["pid"], v["app_id"]]);
        if identity(&w) != identity(&now) || target != terms.target(&now) {
            return Err(stale());
        }
        let writable = w["id"].is_u64() && w["pid"].is_u64() && context["writable"] == true;
        Ok(Self {
            window: identity(&w),
            target,
            context,
            writable,
        })
    }
}

pub enum Request {
    Compose,
    Speech(bool),
    Audio(bool, UnixStream),
    Text(Client),
}

pub struct Voice {
    client: Option<Client>,
    manual: bool,
    accepted: bool,
    preview: Option<Value>,
    pub id: u64,
    pipe: ChildStdin,
    origin: Snapshot,
    agent: bool,
    released: bool,
}

impl Voice {
    pub fn start(
        home: &Path,
        catalog: &Catalog,
        terms: &mut terminal::Terminals,
        menu: Option<Value>,
        request: Request,
        id: u64,
        tx: Sender<Event>,
    ) -> io::Result<Self> {
        let manual = matches!(request, Request::Compose);
        let mut audio = None;
        let (agent, text, client) = match request {
            Request::Audio(agent, stream) => {
                audio = Some(stream);
                (agent, None, None)
            }
            Request::Compose => (true, None, None),
            Request::Speech(agent) => (agent, None, None),
            Request::Text(mut client) => {
                let text = client.request(id, tx.clone())?;
                (true, Some(text), Some(client))
            }
        };
        let origin = Snapshot::read(catalog, terms, menu)?;
        let mut apps = json!({});
        if agent {
            for app in &catalog.apps {
                if missing(app).is_empty() {
                    apps[&app.id] = json!(app.launch.as_ref().unwrap().title);
                }
            }
        }
        let mut command = Command::new("python3");
        let fd = audio.as_ref().map(AsRawFd::as_raw_fd);
        if let Some(fd) = fd {
            // 只在子进程保留本次采音连接。闭包仅调用异步信号安全的 fcntl。
            // audio 持有描述符直到 spawn 返回，其他进程依然使用 CLOEXEC。
            unsafe {
                command.pre_exec(move || {
                    if libc::fcntl(fd, libc::F_SETFD, 0) == -1 {
                        return Err(io::Error::last_os_error());
                    }
                    Ok(())
                });
            }
        }
        let mut child = command
            .arg(home.join("voice.py"))
            .env("AB_DESIGN_HOST", std::env::current_exe()?)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()?;
        let mut pipe = child.stdin.take().unwrap();
        thread::spawn(move || {
            let reader = BufReader::new(child.stdout.take().unwrap());
            for line in reader.lines().map_while(Result::ok) {
                if let Ok(value) = serde_json::from_str(&line)
                    && tx.send(Event::Confirmed(id, value)).is_err()
                {
                    break;
                }
            }
            let _ = child.wait();
            let _ = tx.send(Event::VoiceClosed(id));
        });
        writeln!(
            pipe,
            "{}",
            json!({"manual":manual,"audio_fd":fd, "text":text,"agent":agent,"library":if agent{super::creation::library(catalog,terms)}else{json!({})}, "context":origin.context,
                                  "writable":origin.writable, "apps":apps})
        )?;
        Ok(Self {
            id,
            pipe,
            origin,
            agent,
            manual,
            released: manual || client.is_some(),
            accepted: false,
            preview: None,
            client,
        })
    }

    pub fn release(&mut self) {
        if !self.released {
            self.released = true;
            let _ = writeln!(self.pipe, "release");
        }
    }

    pub fn navigate(&mut self, key: &str) -> bool {
        let draft = self
            .preview
            .as_ref()
            .is_some_and(|plan| plan["kind"] == "create");
        if (self.manual || draft)
            && matches!(
                key,
                "UP" | "DOWN" | "LEFT" | "RIGHT" | "MENU" | "LB" | "RB" | "RT"
            )
            || self.manual && !draft && key == "A"
        {
            let _ = writeln!(self.pipe, "nav {key}");
            return true;
        }
        false
    }

    pub fn accept(&mut self) {
        if self.released && !self.accepted && self.preview.is_some() {
            self.accepted = writeln!(self.pipe, "accept").is_ok();
        }
    }

    pub fn is_text(&self) -> bool {
        self.client.is_some()
    }

    pub fn feedback(&mut self, message: &Value) -> bool {
        if message["kind"] == "pending" {
            if !self.released || self.accepted || !message["plan"].is_object() {
                return true;
            }
            self.accepted = false;
            self.preview = Some(message["plan"].clone());
            if let Some(client) = &mut self.client {
                client.send(&json!({"kind":"pending","value":message["value"]}))
            }
            return true;
        }
        if let Some(client) = &mut self.client
            && matches!(message["kind"].as_str(), Some("answer" | "error"))
        {
            self.accepted = false;
            self.preview = message.get("plan").cloned();
            client.send(&json!({"kind":message["kind"],"value":message["value"]}));
            return true;
        }
        false
    }

    pub fn validate_creation(
        &self,
        plan: &Value,
        catalog: &Catalog,
        terms: &mut terminal::Terminals,
        menu: Option<Value>,
    ) -> io::Result<()> {
        if self.agent
            && self.released
            && self.accepted
            && self.preview.as_ref() == Some(plan)
            && Snapshot::read(catalog, terms, menu)? == self.origin
        {
            Ok(())
        } else {
            Err(stale())
        }
    }
    pub fn created(&mut self, ok: bool, installed: bool) {
        self.preview = None;
        if let Some(client) = &mut self.client {
            client.send(&if ok {
                json!({"kind":"done","value":"已安装，正在打开应用"})
            } else if installed {
                json!({"kind":"error","value":"已安装，请从启动器重新打开应用"})
            } else {
                json!({"kind":"error","value":"未完成，请检查目录及权限"})
            });
        }
        let _ = writeln!(
            self.pipe,
            "{}",
            if ok {
                "done"
            } else if installed {
                "installed"
            } else {
                "reject"
            }
        );
    }
    pub fn report(&mut self, result: io::Result<bool>) {
        self.preview = None;
        let unknown = result
            .as_ref()
            .is_err_and(|e| e.kind() == io::ErrorKind::TimedOut);
        let ok = result.is_ok();
        let verified = result.unwrap_or(false);
        if let Some(client) = &mut self.client {
            client.send(&if ok {
                json!({"kind":"done","value":if verified {"已交付 · 已验证"}else{"已交付 · 未验证"},"delivered":true,"status":if verified {"verified"}else{"delivered"}})
            } else if unknown{
                json!({"kind":"error","value":"等待回执超时，结果未知","delivered":null,"status":"timeout"})
            } else {
                json!({"kind":"error","value":"焦点、模式已变化或应用不可用","delivered":false,"status":"rejected"})
            });
        }
        let _ = writeln!(self.pipe, "{}", if ok { "done" } else { "reject" });
    }

    pub fn apply(
        &self,
        plan: &Value,
        catalog: &Catalog,
        terms: &mut terminal::Terminals,
        menu: Option<Value>,
        tx: Sender<Event>,
    ) -> io::Result<bool> {
        if !self.released
            || !self.accepted
            || self.preview.as_ref() != Some(plan)
            || Snapshot::read(catalog, terms, menu)? != self.origin
        {
            return Err(stale());
        }
        let value = plan["value"].as_str().ok_or_else(stale)?;
        let context = &self.origin.context;
        match plan["kind"].as_str() {
            Some("open") if self.agent => {
                let app = catalog
                    .apps
                    .iter()
                    .find(|a| a.id == value)
                    .ok_or_else(stale)?;
                launch(app, catalog, terms, tx)
            }
            Some("action") if self.agent && context["actions"].get(value).is_some() => {
                let t = self.origin.target.as_ref().ok_or_else(stale)?;
                let app = catalog.terminal(&t.executable).ok_or_else(stale)?;
                return super::capability::apply(catalog, app, value, terms, t);
            }
            Some("text") if !self.is_text() && self.origin.writable && single_line(value) => {
                write_text(catalog, terms, self.origin.target.as_ref(), value)
            }
            _ => Err(stale()),
        }
        .map(|_| false)
    }
}

pub fn write_text(
    catalog: &Catalog,
    terms: &mut terminal::Terminals,
    target: Option<&terminal::Target>,
    value: &str,
) -> io::Result<()> {
    match target {
        Some(t) => super::capability::text(
            catalog.terminal(&t.executable).ok_or_else(stale)?,
            terms,
            t,
            value,
        ),
        None => {
            // 文本不经过命令行参数、剪贴板或 Shell。
            let mut child = Command::new("wtype")
                .arg("-")
                .stdin(Stdio::piped())
                .spawn()?;
            let sent = child.stdin.take().unwrap().write_all(value.as_bytes());
            if !child.wait()?.success() {
                return Err(stale());
            }
            sent
        }
    }
}

pub fn single_line(s: &str) -> bool {
    !s.trim().is_empty()
        && s.chars().count() <= 512
        && !s
            .chars()
            .any(|c| c.is_control() || matches!(c,'\u{2028}'..='\u{202e}'|'\u{2066}'..='\u{2069}'))
}

#[test]
fn text_is_never_a_key_sequence() {
    assert!(single_line("你好，echo \"$USER\""));
    for bad in ["", "a\n", "x\r", "\t", "\x1b[A", "a\u{2028}", "a\u{202e}b"] {
        assert!(!single_line(bad));
    }
}

#[test]
fn only_one_accept_after_release_and_preview() {
    let mut child = Command::new("cat")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut voice = Voice {
        id: 8,
        manual: false,
        pipe: child.stdin.take().unwrap(),
        origin: Snapshot {
            window: Value::Null,
            target: None,
            context: Value::Null,
            writable: false,
        },
        client: None,
        accepted: false,
        preview: None,
        agent: false,
        released: false,
    };
    let pending = json!({"kind":"pending","plan":{"kind":"text","value":"终稿"}});
    voice.feedback(&pending);
    voice.accept();
    voice.release();
    voice.accept();
    assert!(!voice.accepted);
    assert!(voice.feedback(&pending));
    voice.accept();
    voice.accept();
    voice.feedback(&json!({"kind":"pending","plan":{"kind":"text","value":"替换"}}));
    assert_eq!(voice.preview.as_ref(), Some(&pending["plan"]));
    drop(voice);
    assert_eq!(
        child.wait_with_output().unwrap().stdout,
        b"release\naccept\n"
    );
}
