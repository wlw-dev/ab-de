//! 按下 RT 固定模式与目标。短命子进程负责录音、网络和确认浮层，不持有执行通道。
use super::{Event, application, focused, launch, missing, terminal};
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
    io::Error::other("语音操作已失效")
}

impl Snapshot {
    fn read(catalog: &Catalog, terms: &mut terminal::Terminals, menu: bool) -> io::Result<Self> {
        if menu {
            return Ok(Self {
                window: Value::Null,
                target: None,
                context: json!({"app":"launcher"}),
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
        let writable = w["id"].is_u64()
            && w["pid"].is_u64()
            && match (&target, context["app"].as_str()) {
                (Some(t), Some("terminal")) => terms.state(t)["readline"] == true,
                (Some(t), Some("vim")) => t.is_vim() && context["state"]["mode"] == "insert",
                (None, Some("editor")) => !terms.owns(&w),
                _ => false,
            };
        Ok(Self {
            window: identity(&w),
            target,
            context,
            writable,
        })
    }
}

pub struct Voice {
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
        menu: bool,
        agent: bool,
        id: u64,
        tx: Sender<Event>,
    ) -> io::Result<Self> {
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
            json!({"agent":agent, "context":origin.context,
                                  "writable":origin.writable, "apps":apps})
        )?;
        Ok(Self {
            id,
            pipe,
            origin,
            agent,
            released: false,
        })
    }

    pub fn release(&mut self) {
        if !self.released {
            self.released = true;
            let _ = writeln!(self.pipe, "release");
        }
    }

    pub fn accept(&mut self) {
        if self.released {
            let _ = writeln!(self.pipe, "accept");
        }
    }

    pub fn report(&mut self, ok: bool) {
        let _ = writeln!(self.pipe, "{}", if ok { "done" } else { "reject" });
    }

    pub fn apply(
        &self,
        plan: &Value,
        catalog: &Catalog,
        terms: &mut terminal::Terminals,
        menu: bool,
        tx: Sender<Event>,
    ) -> io::Result<()> {
        if !self.released || Snapshot::read(catalog, terms, menu)? != self.origin {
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
                launch(app, terms, tx)
            }
            Some("action") if self.agent && context["actions"].get(value).is_some() => {
                let t = self
                    .origin
                    .target
                    .as_ref()
                    .filter(|t| t.is_vim())
                    .ok_or_else(stale)?;
                let key = match (value, context["state"]["mode"].as_str()) {
                    ("insert", Some("normal")) => "i",
                    ("normal", Some("insert")) => "Escape",
                    _ => return Err(stale()),
                };
                terms.vim(t, key)
            }
            Some("text") if self.origin.writable && single_line(value) => {
                match &self.origin.target {
                    Some(t) if t.is_vim() => terms.vim(t, &format!("text:{value}")),
                    Some(t) => terms.read_line(t, value),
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
