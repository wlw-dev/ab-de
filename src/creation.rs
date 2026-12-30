//! 模型只提出有限的动作顺序与枚举默认值。桌面从已批准定义重新推导文件和预览。
use super::terminal::Terminals;
use ab_core::{Catalog, Recipe};
use serde_json::{Value as V, json};
use sha2::{Digest, Sha256};
use std::{
    env, fs,
    io::{self, Read, Write},
    os::unix::fs::MetadataExt,
    path::{Path, PathBuf},
    process::{Command, Stdio},
};

fn reject() -> io::Error {
    io::Error::other("依赖、权限或组合不符合要求")
}
fn check(ok: bool) -> io::Result<()> {
    if ok { Ok(()) } else { Err(reject()) }
}
fn hash(bytes: impl AsRef<[u8]>) -> String {
    format!("{:x}", Sha256::digest(bytes))
}
fn word(v: &V) -> io::Result<&str> {
    v.as_str().ok_or_else(reject)
}
fn active() -> io::Result<PathBuf> {
    super::data_root()
        .ok_or_else(reject)?
        .join("current")
        .canonicalize()
}
fn eligible(a: &V) -> bool {
    a["agent"] == true
        && a["composable"] == true
        && a["run"]["executor"] == "process.argv@1"
        && a["when"] == json!({})
        && a["parameters"].as_object().is_some_and(|p| {
            p.values().filter(|x| x["type"] == "resource").count() == 1
                && p.values()
                    .all(|x| x["type"] == "resource" || x["type"] == "enum")
        })
}

/// 完整目录只留在宿主。检索时只读短摘要，取命中的公开签名。
pub fn library(c: &Catalog, t: &Terminals) -> V {
    let mut items = json!({});
    for app in c
        .apps
        .iter()
        .chain(&c.descriptions)
        .filter(|a| t.trusted(a))
    {
        let Some(d) = &app.definition else { continue };
        for (name, a) in d["actions"].as_object().unwrap() {
            if eligible(a) {
                items[format!("{}/{}", app.id, name)] = json!({"label":a["label"],"summary":d["summary"],"implements":a["implements"],"parameters":a["parameters"],"returns":a["returns"]});
            }
        }
    }
    items
}

struct Draft {
    preview: V,
    raw: String,
    root: PathBuf,
}
fn simulate(choice: &V) -> io::Result<Draft> {
    let root = active()?;
    let policy: V = serde_json::from_slice(&fs::read(root.join("policy.json"))?)?;
    let approvals = fs::read_to_string(root.join("approved.sha256"))?;
    let mut catalog = Catalog::scan(&root.join("apps"))?;
    check(catalog.skipped.is_empty())?;
    let title = word(&choice["title"])?;
    let steps = choice["steps"].as_array().ok_or_else(reject)?;
    check(
        choice.as_object().is_some_and(|x| x.len() == 2)
            && (1..=4).contains(&steps.len())
            && (1..=20).contains(&title.chars().count())
            && title
                .chars()
                .all(|c| c.is_alphanumeric() || " -_与·".contains(c))
            && !title.trim().is_empty(),
    )?;
    let id = format!("personal-{}", &hash(choice.to_string())[..16]);
    if catalog.apps.iter().chain(&catalog.descriptions).any(|x| {
        x.id == id
            || x.launch
                .as_ref()
                .is_some_and(|l| l.title.trim() == title.trim())
    }) {
        return Err(io::Error::new(io::ErrorKind::AlreadyExists, "应用名已存在"));
    }
    let mut params = json!({});
    let mut returns = json!({});
    let mut plan = Vec::new();
    let mut dependencies = std::collections::BTreeSet::new();
    let mut labels = Vec::new();
    let mut stages = Vec::new();
    let mut previous = V::Null;
    let mut pins = Vec::new();
    let mut used = std::collections::BTreeSet::new();
    for (i, selection) in steps.iter().enumerate() {
        let key = word(&selection["capability"])?;
        check(
            used.insert(key)
                && selection.as_object().is_some_and(|o| {
                    o.keys()
                        .all(|k| matches!(k.as_str(), "capability" | "options"))
                }),
        )?;
        let (target, name) = key.split_once('/').ok_or_else(reject)?;
        let item = catalog.recipe(target).ok_or_else(reject)?;
        check(
            policy["apps"][target]["digest"] == item.source_digest
                && approvals.lines().any(|s| s == item.source_digest),
        )?;
        pins.push(item.source_digest.clone());
        let spec = item.action(name).ok_or_else(reject)?;
        check(eligible(spec))?;
        let rev = &item.definition.as_ref().unwrap()["revision"];
        let run = &spec["run"];
        for cmd in [&run["program"], &spec["verify"]["probe"]["program"]] {
            let program = word(cmd)?;
            let info = Path::new("/usr/bin").join(program).symlink_metadata()?;
            check(
                info.is_file()
                    && info.uid() == 0
                    && info.mode() & 0o6022 == 0
                    && info.mode() & 0o111 != 0,
            )?;
            dependencies.insert(program.to_string());
        }
        let mut options = selection.get("options").cloned().unwrap_or(json!({}));
        let opts = options.as_object_mut().ok_or_else(reject)?;
        let mut args = json!({});
        let mut detail = vec![word(&spec["label"])?.to_owned()];
        for (k, t) in spec["parameters"].as_object().unwrap() {
            if t["type"] == "resource" {
                if i == 0 {
                    params["input"] = t.clone();
                    args[k] = json!({"param":"input"});
                } else {
                    args[k] = json!({"from":previous});
                }
            } else {
                let value = opts
                    .remove(k)
                    .or_else(|| t.get("default").cloned())
                    .ok_or_else(reject)?;
                check(ab_core::capability::accepts(t, &value))?;
                let option = t["values"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .find(|x| x.get("id").unwrap_or(x) == &value)
                    .ok_or_else(reject)?;
                detail.push(word(option.get("label").unwrap_or(option))?.to_owned());
                if i == 0 {
                    let param = format!("option_{k}");
                    params[&param] = t.clone();
                    params[&param].as_object_mut().unwrap().remove("required");
                    params[&param]["default"] = value;
                    args[k] = json!({"param":param});
                } else {
                    args[k] = value
                }
            }
        }
        check(opts.is_empty())?;
        let step = format!("step{}", i + 1);
        let field = word(&run["output"]["as"])?;
        let out = &spec["returns"][field];
        previous = json!([step, field]);
        returns[&step] = json!({"type":"resource","resource":out["resource"],"label":out.get("label").unwrap_or(&spec["label"]),"from":previous});
        stages.push(json!({"label":detail[0],"settings":detail[1..],"output":returns[&step]["label"],"same_bytes":spec["verify"].get("same_bytes").is_some()}));
        labels.push(detail.join(" · "));
        plan.push(json!({"id":step,"target":target,"action":name,"revision":rev,"args":args}));
    }
    let summary = labels.join(" → ");
    let definition = json!({"version":2,"revision":1,"kind":"application","interface":"virtual","id":id,
        "launch":{"title":title,"requires":dependencies},"summary":summary,
        "actions":{"start":{"label":"开始处理","parameters":params,"returns":returns,"run":{"type":"sequence","steps":plan}}},"bindings":[]});
    let raw = format!("---\n{}\n---\n", serde_json::to_string_pretty(&definition)?);
    let app = Recipe::parse(&raw).map_err(io::Error::other)?;
    app.form().map_err(io::Error::other)?;
    catalog.apps.push(app);
    let node = catalog
        .template(&id, "start", false)
        .map_err(io::Error::other)?;
    // 演练只使用占位符，不访问用户文件或调用任何进程。
    let input = json!({"input":{"resource":params["input"]["resource"],"handle":"simulation"}});
    let mut results = Vec::new();
    for (i, leaf) in node["children"].as_array().unwrap().iter().enumerate() {
        ab_core::capability::step_args(&node, i, &input, &json!({}), &results)
            .map_err(io::Error::other)?;
        let field = word(&leaf["spec"]["run"]["output"]["as"])?;
        results.push(json!({(field):{"resource":leaf["spec"]["returns"][field]["resource"],"handle":format!("test_{i}")}}));
    }
    let seal = hash(json!([root, pins, raw]).to_string());
    let detail = format!(
        "{title}\n{summary}\n运行时选文件，同目录新增 {} 份，禁止覆盖",
        steps.len()
    );
    let preview = json!({"kind":"create","value":id,"choice":choice,"steps":stages,"detail":detail,"seal":seal});
    Ok(Draft { preview, raw, root })
}

pub fn preview() -> io::Result<()> {
    let choice: V = serde_json::from_reader(io::stdin().take(8192))?;
    match simulate(&choice) {
        Ok(draft) => println!("{}", draft.preview),
        Err(error) => {
            let reason = match error.kind() {
                io::ErrorKind::AlreadyExists => "duplicate",
                io::ErrorKind::NotFound => "missing",
                _ => "invalid",
            };
            println!("{}", json!({"error":reason}));
            return Err(error);
        }
    }
    Ok(())
}

/// 安装器在排他锁内复核代次和摘要。只允许新增本次预览的虚拟入口。
pub fn install(plan: &V, terms: &mut Terminals) -> io::Result<(PathBuf, Catalog)> {
    let draft = simulate(&plan["choice"])?;
    check(plan == &draft.preview)?;
    let policy: V = serde_json::from_slice(&fs::read(draft.root.join("policy.json"))?)?;
    check(policy["apps"] == terms.policy["apps"])?;
    let id = word(&plan["value"])?;
    let home = super::data_root().ok_or_else(reject)?;
    let file = home.join(format!("{id}.abr"));
    let mut out = fs::File::create_new(&file)?;
    let status = (|| -> io::Result<_> {
        out.write_all(draft.raw.as_bytes())?;
        let mut child = Command::new(env::current_exe()?)
            .arg("--install")
            .arg("--derived")
            .arg(hash(&draft.raw))
            .arg("--base")
            .arg(&draft.root)
            .arg(&file)
            .stdin(Stdio::piped())
            .stdout(Stdio::null())
            .spawn()?;
        // 只在桌面确认及二次模拟一致后提交这一份新增计划。安装器仍核对完整变更集。
        child.stdin.take().unwrap().write_all(b"yes\n")?;
        child.wait()
    })();
    let _ = fs::remove_file(file);
    check(status?.success())?;
    let new = active()?;
    let policy: V = serde_json::from_slice(&fs::read(new.join("policy.json"))?)?;
    check(
        policy["previous"] == draft.root.to_str().ok_or_else(reject)?
            && policy["apps"][id]["digest"] == hash(draft.raw),
    )?;
    let dir = new.join("apps");
    let catalog = Catalog::scan(&dir)?;
    check(catalog.skipped.is_empty())?;
    terms.policy["apps"] = policy["apps"].clone();
    Ok((dir, catalog))
}
