//! 宿主只提供已实现的协议。应用描述不能把任意进程声明成受信任提供者。
use super::{
    Event, focused,
    terminal::{Target, Terminals},
};
use ab_core::{Caller, Catalog, Recipe};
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
fn manual_method(method: &str) -> bool {
    matches!(
        method,
        "input.key" | "app.close" | "document.save" | "document.recent"
    )
}

const DIRECT: &str = "wayland@1";
fn deny() -> io::Error {
    io::Error::other("动作或状态不可用")
}

pub fn state(app: &Recipe, terms: &Terminals, t: &Target) -> Value {
    let out = json!({});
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
        let mut samples = json!({});
        for field in names {
            let key = field.as_str().unwrap();
            samples[BRIDGE][key] = sample["state"][key].clone();
        }
        return app.project_state(&samples);
    }
    out
}

pub fn agent_allowed(app: &Recipe, terms: &Terminals, t: &Target, name: &str) -> bool {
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

pub fn writable(app: &Recipe, terms: &Terminals, t: Option<&Target>, state: &Value) -> bool {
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
        && app
            .prepare_action(name, &json!({}), state, Caller::Manual)
            .is_ok()
        && match t {
            Some(t) => {
                a["run"]["executor"] == BRIDGE && terms.connection(app, t, "input.text").is_some()
            }
            None => app.kind == "gui" && a["run"]["executor"] == DIRECT,
        }
}

fn require_fields(app: &Recipe, a: &Value) -> io::Result<Value> {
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

pub fn text(app: &Recipe, terms: &mut Terminals, t: &Target, value: &str) -> io::Result<()> {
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
    app: &Recipe,
    name: &str,
    terms: &Terminals,
    t: &Target,
    document: Option<&Value>,
) -> io::Result<impl FnOnce() -> io::Result<()> + Send + 'static> {
    let action = app.action(name).ok_or_else(deny)?;
    let run = &action["run"];
    let method = run["method"].as_str().ok_or_else(deny)?;
    if run["executor"] != BRIDGE || !manual_method(method) || action["parameters"] != json!({}) {
        return Err(deny());
    }
    let link = terms.connection(app, t, method).ok_or_else(deny)?;
    if link.pull() {
        return Err(deny());
    }
    let mut required = require_fields(app, action)?;
    if let Some(state) = document {
        // 将确认过的缓冲区及修订号交给桥接端，在实际写入或退出时再次核验。
        for field in ["buffer", "tick", "modified"] {
            if let Some(value) = state.get(field) {
                required[field] = value.clone();
            }
        }
    }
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

/// 只调用已声明的手动动作。任何一步未获回执时保留终端，禁止回退到关掉外层窗口。
pub fn close_document(
    app: &Recipe,
    terms: &Terminals,
    target: &Target,
    before: &Value,
    save: bool,
) -> io::Result<()> {
    let send = |method: &str, current: &Value| {
        let action = app
            .available_actions(current, Caller::Manual)
            .find(|candidate| {
                app.action(candidate.id).is_some_and(|action| {
                    let run = &action["run"];
                    run["executor"] == BRIDGE
                        && run["method"] == method
                        && (method != "input.key" || run["key"] == "Escape")
                })
            })
            .ok_or_else(deny)?;
        dispatch(app, action.id, terms, target, Some(current))?()
    };
    let mut current = before.clone();
    if current["mode"] == "insert" {
        send("input.key", &current)?;
        for delay in [8, 16, 32, 48] {
            thread::sleep(Duration::from_millis(delay));
            current = state(app, terms, target);
            if current["mode"] == "normal" {
                break;
            }
        }
        if current["mode"] != "normal"
            || current["buffer"] != before["buffer"]
            || current["tick"] != before["tick"]
        {
            return Err(deny());
        }
    }
    if save {
        if current["modified"] != true {
            return Err(deny());
        }
        send("document.save", &current)?;
        current = state(app, terms, target);
        if current["buffer"] != before["buffer"] || current["modified"] != false {
            return Err(deny());
        }
    }
    if current["modified"] == true {
        return Err(deny());
    }
    send("app.close", &current)
}

/// 仅在用户打开面板时探测。真正执行仍走 manual 的目标与条件复核。
pub fn available(app: &Recipe, name: &str, terms: &Terminals, target: Option<&Target>) -> bool {
    let Some(a) = app.action(name) else {
        return false;
    };
    let run = &a["run"];
    if a["parameters"] != json!({}) {
        return false;
    }
    match (run["executor"].as_str(), run["method"].as_str()) {
        (Some(DIRECT), Some("input.key")) => direct_key(run).is_some(),
        (Some(BRIDGE), Some(method)) => target
            .and_then(|t| terms.connection(app, t, method))
            .is_some_and(|c| {
                if c.pull() {
                    method == "terminal.exec"
                        && terms.policy["apps"][&app.id]["commands"]
                            .as_array()
                            .is_some_and(|list| list.contains(&run["program"]))
                } else {
                    manual_method(method)
                }
            }),
        _ => false,
    }
}

fn direct_key(run: &Value) -> Option<&str> {
    run["key"].as_str().filter(|key| {
        matches!(
            *key,
            "Left" | "Right" | "Up" | "Down" | "Return" | "Escape" | "BackSpace" | "F10"
        )
    })
}

pub fn manual(
    app: &Recipe,
    name: &str,
    terms: &mut Terminals,
    t: Option<&Target>,
    window: &Value,
) -> io::Result<()> {
    let a = app.action(name).ok_or_else(deny)?;
    let run = &a["run"];
    if run["executor"] == BRIDGE && run["method"].as_str().is_some_and(manual_method) {
        let send = dispatch(app, name, terms, t.ok_or_else(deny)?, None)?;
        return terms.submit(send);
    }
    app.prepare_action(name, &json!({}), &json!({}), Caller::Manual)
        .map_err(io::Error::other)?;
    if run["executor"] == DIRECT && run["method"] == "input.key" {
        let key = direct_key(run).ok_or_else(deny)?;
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

pub fn apply(
    catalog: &Catalog,
    app: &Recipe,
    name: &str,
    terms: &Terminals,
    t: &Target,
) -> io::Result<bool> {
    use ab_core::capability::{Evidence, verify_result};
    let before = state(app, terms, t);
    let plan = catalog
        .plan(
            &app.id,
            name,
            &json!({}),
            &before,
            Caller::Agent,
            |recipe, action| agent_allowed(recipe, terms, t, action),
        )
        .map_err(io::Error::other)?;
    let verify = &plan.template["spec"]["verify"];
    let field = verify["field"].as_str().ok_or_else(deny)?;
    if before[field] == verify["equals"] {
        return Err(deny());
    }
    dispatch(app, name, terms, t, None)?()?;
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
        if verify_result(
            &plan.template,
            &plan.args,
            Evidence::State(&after),
            &json!({}),
        )
        .is_ok()
        {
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
    let app = catalog.recipe(node["id"].as_str().unwrap()).unwrap();
    node["digest"] = json!(app.source_digest);
    for sub in node["children"].as_array_mut().unwrap() {
        provenance(catalog, sub)
    }
}
pub fn form(app: &Recipe, catalog: &Catalog, tx: Sender<Event>) -> io::Result<()> {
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
