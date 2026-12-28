//! 宿主只提供已实现的协议。应用描述不能把任意进程声明成受信任提供者。
use super::{
    Event, focused,
    terminal::{Target, Terminals},
};
use ab_core::{Catalog, Manuscript};
use serde_json::{Value, json};
use std::sync::{
    Arc,
    atomic::{AtomicBool, Ordering},
};
use std::{
    io::{self, Write},
    process::{Command, Stdio},
    sync::mpsc::{self, Sender, SyncSender},
    thread,
    time::{Duration, Instant},
};

const BRIDGE: &str = "ab.bridge@1";
const DIRECT: &str = "wayland@1";
fn deny() -> io::Error {
    io::Error::other("动作或状态不可用")
}

pub fn state(app: &Manuscript, terms: &Terminals, t: &Target) -> Value {
    let mut out = json!({});
    let Some(link) = terms.connection(app, t, "state.get") else {
        return out;
    };
    let fields = app.definition.as_ref().unwrap()["state"]
        .as_object()
        .unwrap();
    let names: Vec<_> = fields
        .values()
        .filter(|f| f["provider"] == BRIDGE && link.provides(f["field"].as_str().unwrap()))
        .map(|f| &f["field"])
        .collect();
    if names.is_empty() {
        return out;
    }
    if let Ok(sample) = link.request(json!({"method":"state.get","fields":names})) {
        for (name, f) in fields {
            let key = f["field"].as_str().unwrap();
            if f["provider"] == BRIDGE
                && link.provides(key)
                && ab_core::capability::accepts(f, &sample["state"][key])
            {
                out[name] = sample["state"][key].clone()
            }
        }
    }
    out
}

pub fn agent_allowed(app: &Manuscript, terms: &Terminals, t: &Target, name: &str) -> bool {
    app.action(name).is_some_and(|a| {
        a["agent"] == true
            && a["parameters"] == json!({})
            && a["run"]["executor"] == BRIDGE
            && a["run"]["method"] == "input.key"
            && a["verify"]["field"].is_string()
            && terms
                .connection(app, t, "input.key")
                .is_some_and(|c| !c.pull())
    })
}

pub fn writable(app: &Manuscript, terms: &Terminals, t: Option<&Target>, state: &Value) -> bool {
    if !terms.trusted(app) {
        return false;
    }
    let Some(d) = &app.definition else {
        return false;
    };
    let mut actions = d["actions"]
        .as_object()
        .unwrap()
        .iter()
        .filter(|(_, a)| a["implements"] == "text.insert");
    let Some((name, a)) = actions.next() else {
        return false;
    };
    actions.next().is_none()
        && a["run"]["method"] == "input.text"
        && app.prepare(name, &json!({}), state, false).is_ok()
        && match t {
            Some(t) => {
                a["run"]["executor"] == BRIDGE && terms.connection(app, t, "input.text").is_some()
            }
            None => app.kind == "gui" && a["run"]["executor"] == DIRECT,
        }
}

fn require_fields(app: &Manuscript, a: &Value) -> io::Result<Value> {
    let d = app.definition.as_ref().ok_or_else(deny)?;
    let mut required = json!({});
    for (k, v) in a["when"].as_object().unwrap() {
        let f = &d["state"][k];
        let name = f["field"].as_str().ok_or_else(deny)?;
        if f["provider"] != BRIDGE || required.get(name).is_some() {
            return Err(deny());
        }
        required[name] = v.clone()
    }
    Ok(required)
}

pub fn text(app: &Manuscript, terms: &mut Terminals, t: &Target, value: &str) -> io::Result<()> {
    let fresh = state(app, terms, t);
    if !writable(app, terms, Some(t), &fresh) || terms.target(&focused()?).as_ref() != Some(t) {
        return Err(deny());
    }
    let link = terms.connection(app, t, "input.text").ok_or_else(deny)?;
    if link.pull() {
        return terms.deliver(t, format!("text:{value}"));
    }
    let a = app.definition.as_ref().unwrap()["actions"]
        .as_object()
        .unwrap()
        .values()
        .find(|x| x["implements"] == "text.insert")
        .unwrap();
    link.request(json!({"method":"input.text","text":value,"require":require_fields(app,a)?}))?;
    Ok(())
}

fn dispatch(
    app: &Manuscript,
    name: &str,
    terms: &Terminals,
    t: &Target,
) -> io::Result<impl FnOnce() -> io::Result<()> + Send + 'static> {
    let action = app.action(name).ok_or_else(deny)?;
    let run = &action["run"];
    let method = run["method"].as_str().ok_or_else(deny)?;
    if run["executor"] != BRIDGE
        || !matches!(method, "input.key" | "app.close")
        || action["parameters"] != json!({})
    {
        return Err(deny());
    }
    let link = terms.connection(app, t, method).ok_or_else(deny)?;
    if link.pull() {
        return Err(deny());
    }
    let required = require_fields(app, action)?;
    let req = json!({"method":method,"key":run["key"],"require":required});
    let focus = terms.focus.clone();
    let epoch = focus.load(Ordering::Acquire);
    let expected = focused()?;
    if terms.target(&expected).as_ref() != Some(t) {
        return Err(deny());
    }
    let started = Instant::now();
    Ok(move || {
        let fields: Vec<_> = required.as_object().unwrap().keys().collect();
        let valid = || {
            link.live()
                && started.elapsed() < Duration::from_millis(150)
                && epoch == focus.load(Ordering::Acquire)
        };
        if !valid() {
            return Err(deny());
        }
        if !fields.is_empty() {
            if !fields.iter().all(|k| link.provides(k)) {
                return Err(deny());
            }
            let reply = link.request(json!({"method":"state.get","fields":fields}))?;
            if reply["state"] != required {
                return Err(deny());
            }
        }
        let w = focused()?;
        if !valid()
            || ["id", "pid", "app_id"]
                .iter()
                .any(|k| w[*k] != expected[*k])
        {
            return Err(deny());
        }
        link.request(req)?;
        Ok(())
    })
}

pub fn manual(
    app: &Manuscript,
    name: &str,
    terms: &mut Terminals,
    t: Option<&Target>,
    window: &Value,
) -> io::Result<()> {
    let a = app.action(name).ok_or_else(deny)?;
    let run = &a["run"];
    if run["executor"] == BRIDGE
        && matches!(run["method"].as_str(), Some("input.key" | "app.close"))
    {
        let send = dispatch(app, name, terms, t.ok_or_else(deny)?)?;
        return terms.submit(send);
    }
    app.prepare(name, &json!({}), &json!({}), false)
        .map_err(io::Error::other)?;
    if run["executor"] == DIRECT && run["method"] == "input.key" {
        let key = run["key"].as_str().ok_or_else(deny)?;
        if !matches!(
            key,
            "Left" | "Right" | "Up" | "Down" | "Return" | "Escape" | "BackSpace" | "F10"
        ) {
            return Err(deny());
        }
        return terms.send_key(t, window, key);
    }
    if run["executor"] == BRIDGE && run["method"] == "terminal.exec" {
        let target = t.ok_or_else(deny)?;
        let program = run["program"].as_str().ok_or_else(deny)?;
        if !terms
            .connection(app, target, "terminal.exec")
            .is_some_and(|c| c.pull())
        {
            return Err(deny());
        }
        let root = terms.generation.as_ref().ok_or_else(deny)?;
        if !terms.policy["apps"][&app.id]["commands"]
            .as_array()
            .is_some_and(|list| list.iter().any(|s| s == program))
        {
            return Err(deny());
        }
        let wrapper = root.join("bin").join(program);
        let path = if wrapper.is_file() {
            wrapper
        } else {
            std::path::Path::new("/usr/bin").join(program)
        };
        if !path.is_file()
            || path
                .to_str()
                .is_none_or(|p| p.chars().any(char::is_control))
        {
            return Err(deny());
        }
        return terms.deliver(target, format!("exec:{}", path.display()));
    }
    Err(deny())
}

pub fn apply(app: &Manuscript, name: &str, terms: &Terminals, t: &Target) -> io::Result<bool> {
    if !agent_allowed(app, terms, t, name) {
        return Err(deny());
    }
    let before = state(app, terms, t);
    app.prepare(name, &json!({}), &before, true)
        .map_err(io::Error::other)?;
    let verify = &app.action(name).unwrap()["verify"];
    let field = verify["field"].as_str().ok_or_else(deny)?;
    if before[field] == verify["equals"] {
        return Err(deny());
    }
    dispatch(app, name, terms, t)?()?;
    let start = Instant::now();
    let limit = Duration::from_millis(verify["timeout_ms"].as_u64().unwrap_or(0).min(150));
    // 只在请求后限次回读。同一目标的异步交付可能在下一轮事件循环才生效。
    for delay in [8, 16, 32, 48] {
        if start.elapsed() >= limit {
            break;
        }
        thread::sleep(Duration::from_millis(delay));
        if start.elapsed() >= limit || terms.target(&focused()?).as_ref() != Some(t) {
            break;
        }
        let after = state(app, terms, t);
        if after[field] == verify["equals"] {
            return Ok(start.elapsed() <= limit && terms.target(&focused()?).as_ref() == Some(t));
        }
        if after[field].is_null() {
            break;
        }
    }
    Ok(false)
}

pub struct Form {
    active: Arc<AtomicBool>,
    pub keys: SyncSender<String>,
    pub pid: u32,
    pub context: Value,
}
impl Drop for Form {
    fn drop(&mut self) {
        self.active.store(false, Ordering::Release);
    }
}
fn provenance(catalog: &Catalog, node: &mut Value) {
    let app = catalog
        .apps
        .iter()
        .chain(&catalog.descriptions)
        .find(|x| x.id == node["id"])
        .unwrap();
    node["digest"] = json!(app.source_digest);
    for sub in node["children"].as_array_mut().unwrap() {
        provenance(catalog, sub)
    }
}
pub fn form(app: &Manuscript, catalog: &Catalog, tx: Sender<Event>) -> io::Result<()> {
    let d = app
        .definition
        .as_ref()
        .ok_or_else(|| io::Error::other("缺少定义"))?;
    let mut nodes = Vec::new();
    for form in app.form().map_err(io::Error::other)? {
        let name = form["action"].as_str().unwrap();
        let mut node = catalog
            .template(&app.id, name, false)
            .map_err(io::Error::other)?;
        node["fields"] = form["fields"].clone();
        provenance(catalog, &mut node);
        nodes.push(node);
    }
    let spec = json!({"title":d["launch"]["title"],"summary":d["summary"],"nodes":nodes});
    let home = std::env::var_os("AB_DE_HOME").ok_or_else(|| io::Error::other("缺少 AB_DE_HOME"))?;
    let mut child = Command::new("python3")
        .arg(std::path::PathBuf::from(home).join("forms.py"))
        .stdin(Stdio::piped())
        .stdout(Stdio::null())
        .spawn()?;
    let mut pipe = child.stdin.take().unwrap();
    let pid = child.id();
    let closed = tx.clone();
    thread::spawn(move || {
        let _ = child.wait();
        let _ = closed.send(Event::FormClosed(pid));
    });
    let (keys, rx) = mpsc::sync_channel::<String>(32);
    let active = Arc::new(AtomicBool::new(true));
    let live = Arc::clone(&active);
    // 大表单及 GTK 冷启动不能占用手柄事件线程。
    thread::spawn(move || {
        if writeln!(pipe, "{spec}").is_ok() {
            for key in rx {
                if !live.load(Ordering::Acquire) || writeln!(pipe, "{key}").is_err() {
                    break;
                }
            }
        }
    });
    // 表单的动作只在独立的本地表单内确认。不能借用下层窗口的动作。
    let mut context = app.context(&json!({}));
    context["actions"] = json!({});
    context["parameters"] = json!({});
    tx.send(Event::FormOpened(Form {
        active,
        keys,
        pid,
        context,
    }))
    .map_err(io::Error::other)
}
