//! 语音与文字共用焦点快照和确认浮层。助手进程不持有执行通道。
use super::{Event, application, assistant::Client, focused, launch, missing, terminal};
use ab_core::Catalog;
use serde_json::{Value, json};
use std::{
    io::{self, BufRead, BufReader, Write},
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
    Speech(bool),
    Text(Client),
}

pub struct Voice {
    client: Option<Client>,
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
        let (agent, text, client) = match request {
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
        let mut child = Command::new("python3")
            .arg(home.join("voice.py"))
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
            json!({"text":text,"agent":agent, "context":origin.context,
                                  "writable":origin.writable, "apps":apps})
        )?;
        Ok(Self {
            id,
            pipe,
            origin,
            agent,
            released: client.is_some(),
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

    pub fn accept(&mut self) {
        if self.released && (self.client.is_none() || self.preview.is_some()) {
            self.accepted = writeln!(self.pipe, "accept").is_ok();
        }
    }

    pub fn is_text(&self) -> bool {
        self.client.is_some()
    }

    pub fn feedback(&mut self, message: &Value) -> bool {
        if let Some(client) = &mut self.client
            && matches!(
                message["kind"].as_str(),
                Some("answer" | "pending" | "error")
            )
        {
            self.accepted = false;
            self.preview = message.get("plan").cloned();
            client.send(&json!({"kind":message["kind"],"value":message["value"]}));
            return true;
        }
        false
    }

    pub fn report(&mut self, result: io::Result<bool>) {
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
            || (self.is_text() && self.preview.as_ref() != Some(plan))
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
                return super::capability::apply(app, value, terms, t);
            }
            Some("text") if !self.is_text() && self.origin.writable && single_line(value) => {
                match &self.origin.target {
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
            _ => Err(stale()),
        }
        .map(|_| false)
    }
}

fn single_line(s: &str) -> bool {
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
