//! 临时动作面板。界面只收到动作标识、名称和可选的快捷键提示。
use super::{Event, capability, focused, matching, terminal, voice};
use ab_core::{Caller, Catalog, Recipe};
use serde_json::{Value, json};
use std::{
    io::{self, Write},
    path::Path,
    process::{ChildStdin, Command, Stdio},
    sync::mpsc::Sender,
    thread,
};

#[derive(PartialEq)]
struct Snapshot {
    window: Value,
    target: Option<terminal::Target>,
    state: Value,
    spec: Value,
}

fn stale() -> io::Error {
    io::Error::other("当前动作已失效，请重新打开面板")
}

fn action_rows(app: &Recipe, state: &Value, available: impl Fn(&str) -> bool) -> Vec<Value> {
    let mut hints = std::collections::BTreeMap::new();
    for (key, id, _) in app.manual_bindings(state) {
        if key == "fn:B"
            && !app
                .action(id)
                .is_some_and(|a| a["run"]["method"] == "app.close")
        {
            continue;
        }
        hints.entry(id).or_insert(key);
    }
    app.available_actions(state, Caller::Manual)
        .filter(|a| available(a.id))
        .map(
            |a| json!({"action":a.id,"label":a.label,"key":hints.get(a.id).copied().unwrap_or("")}),
        )
        .collect()
}

fn snapshot(catalog: &Catalog, terms: &mut terminal::Terminals) -> io::Result<Snapshot> {
    let w = focused()?;
    let target = terms.target(&w);
    let mut state = json!({});
    let mut spec = json!({"title":"当前应用","rows":[],"writable":false});
    if let Some(app) = matching(catalog, terms, &w, target.as_ref()) {
        if let Some(t) = &target {
            state = capability::state(app, terms, t);
        }
        let rows = if app.definition.is_some() {
            action_rows(app, &state, |name| {
                capability::available(app, name, terms, target.as_ref())
            })
        } else {
            app.manual_bindings(&state)
                .filter(|(key, _, _)| {
                    if *key == "fn:B" {
                        return false;
                    }
                    app.resolve(key, &state).is_some_and(|run| {
                        super::legacy_key(run).is_some()
                            || (run["type"] == "app.action"
                                && run["name"] == "window.close"
                                && target.as_ref().is_none_or(|t| t.standalone(&app.id, &w)))
                    })
                })
                .map(|(key, _, label)| json!({"key":key,"label":label}))
                .collect()
        };
        spec = json!({
            "title": app.launch.as_ref().map(|l| &l.title).unwrap_or(&app.id),
            "rows": rows,
            "writable": w["pid"].is_u64() && capability::writable(app,terms,target.as_ref(),&state)
        });
    }
    Ok(Snapshot {
        window: json!([w["id"], w["app_id"], w["pid"]]),
        target,
        state,
        spec,
    })
}

fn request_close(w: &Value) -> io::Result<()> {
    let id = w["id"].as_u64().ok_or_else(stale)?;
    let now = focused()?;
    if ["id", "app_id", "pid"].iter().any(|k| now[*k] != w[*k]) {
        return Err(stale());
    }
    super::ipc(json!({"Action":{"CloseWindow":{"id":id}}}))?;
    Ok(())
}

// 终端窗口的关闭请求不会自动触发其中编辑器的保存流程。
fn close_snapshot(catalog: &Catalog, terms: &terminal::Terminals, w: &Value) -> Snapshot {
    let target = terms.target(w);
    let app = matching(catalog, terms, w, target.as_ref());
    let state = app
        .zip(target.as_ref())
        .map_or_else(|| json!({}), |(a, t)| capability::state(a, terms, t));
    let declared = |method: &str| {
        app.and_then(|a| a.definition.as_ref())
            .and_then(|d| d["actions"].as_object())
            .is_some_and(|actions| {
                actions
                    .values()
                    .any(|a| a["run"]["executor"] == "ab.bridge@1" && a["run"]["method"] == method)
            })
    };
    let kind = if !declared("app.close") {
        "terminal"
    } else if state["modified"] == true && declared("document.save") {
        "save"
    } else if state["modified"] == false {
        "clean"
    } else {
        "blocked"
    };
    let title = app
        .and_then(|a| a.launch.as_ref())
        .map_or("终端", |l| l.title.as_str());
    Snapshot {
        window: json!([w["id"], w["app_id"], w["pid"]]),
        target,
        state,
        spec: json!({"title":title,"close":kind}),
    }
}

pub struct Panel {
    origin: Snapshot,
    pipe: ChildStdin,
    pub id: u64,
}

impl Panel {
    pub fn open(
        home: &Path,
        catalog: &Catalog,
        terms: &mut terminal::Terminals,
        id: u64,
        tx: Sender<Event>,
    ) -> io::Result<Self> {
        Self::show(home, snapshot(catalog, terms)?, id, tx)
    }

    pub fn close_window(
        home: &Path,
        catalog: &Catalog,
        terms: &terminal::Terminals,
        id: u64,
        tx: Sender<Event>,
    ) -> io::Result<Option<Self>> {
        let w = focused()?;
        if !w["id"].is_u64() {
            return Ok(None);
        }
        if !terms.owns(&w) {
            // 普通应用自行处理保存提示，允许拒绝关闭。
            request_close(&w)?;
            return Ok(None);
        }
        let origin = close_snapshot(catalog, terms, &w);
        if origin.spec["close"] == "clean" {
            let t = origin.target.as_ref().ok_or_else(stale)?;
            let app = matching(catalog, terms, &w, Some(t)).ok_or_else(stale)?;
            capability::close_document(app, terms, t, &origin.state, false)?;
            return Ok(None);
        }
        Self::show(home, origin, id, tx).map(Some)
    }

    fn show(home: &Path, origin: Snapshot, id: u64, tx: Sender<Event>) -> io::Result<Self> {
        let mut child = Command::new("python3")
            .arg(home.join("actions.py"))
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()?;
        let mut pipe = child.stdin.take().unwrap();
        thread::spawn(move || {
            let selection = child
                .wait_with_output()
                .ok()
                .filter(|o| o.status.success())
                .and_then(|o| serde_json::from_slice(&o.stdout).ok())
                .unwrap_or(Value::Null);
            let _ = tx.send(Event::PanelClosed(id, selection));
        });
        writeln!(pipe, "{}", origin.spec)?;
        Ok(Self { origin, pipe, id })
    }

    pub fn owns(&self, id: u64) -> bool {
        self.origin.window[0] == id
    }

    pub fn key(&mut self, key: &str) -> io::Result<()> {
        writeln!(self.pipe, "{key}")
    }

    pub fn finish(
        self,
        choice: Value,
        catalog: &Catalog,
        terms: &mut terminal::Terminals,
    ) -> io::Result<()> {
        if choice.is_null() {
            return Ok(());
        }
        if let Some(kind) = self.origin.spec.get("close") {
            let w = focused()?;
            if choice["close"] != *kind
                || !terms.owns(&w)
                || close_snapshot(catalog, terms, &w) != self.origin
            {
                return Err(stale());
            }
            return match kind.as_str() {
                Some("terminal") => request_close(&w),
                Some("save") => {
                    let t = self.origin.target.as_ref().ok_or_else(stale)?;
                    let app = matching(catalog, terms, &w, Some(t)).ok_or_else(stale)?;
                    capability::close_document(app, terms, t, &self.origin.state, true)
                }
                _ => Err(stale()),
            };
        }
        if snapshot(catalog, terms)? != self.origin {
            return Err(stale());
        }
        let w = focused()?;
        if json!([w["id"], w["app_id"], w["pid"]]) != self.origin.window
            || terms.target(&w) != self.origin.target
        {
            return Err(stale());
        }
        let spec = &self.origin.spec;
        if let Some(text) = choice["text"].as_str() {
            if spec["writable"] != true || !voice::single_line(text) {
                return Err(stale());
            }
            return voice::write_text(catalog, terms, self.origin.target.as_ref(), text);
        }
        if let Some(name) = choice["action"].as_str() {
            let app =
                matching(catalog, terms, &w, self.origin.target.as_ref()).ok_or_else(stale)?;
            if !spec["rows"]
                .as_array()
                .unwrap()
                .iter()
                .any(|row| row["action"] == name)
            {
                return Err(stale());
            }
            return capability::manual(app, name, terms, self.origin.target.as_ref(), &w);
        }
        let key = choice["key"].as_str().ok_or_else(stale)?;
        if !spec["rows"]
            .as_array()
            .unwrap()
            .iter()
            .any(|row| row.get("action").is_none() && row["key"] == key)
        {
            return Err(stale());
        }
        super::application_at(catalog, terms, Some(key), w)?;
        Ok(())
    }
}

#[test]
fn manual_action_without_key_requires_host_support() {
    let app = Recipe::parse("---\nversion: 2\nrevision: 1\nid: demo\nkind: application\ninterface: gui\nmatch: [demo]\nactions:\n  leave: {label: 返回, run: {type: call, executor: wayland@1, method: input.key, key: Escape}}\nbindings: []\n---\n").unwrap();
    assert_eq!(
        action_rows(&app, &json!({}), |_| true),
        vec![json!({"action":"leave","key":"","label":"返回"})]
    );
    assert!(action_rows(&app, &json!({}), |_| false).is_empty());
}
