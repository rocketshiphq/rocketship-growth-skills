// The audit is a verbatim copy of skills/meta-scale-audit/scripts/meta_scale_audit.py.
// Only public runtime files are fetched. All export contents live in the worker's memory.
const base = "https://cdn.jsdelivr.net/npm/pyodide@0.27.7/";
const digests = {
  "pyodide.js": "tMsjpTq6GcIhZZuftAovGCgdaFaR3AZkf7Cv0Ggbr5g=",
  "pyodide.asm.js": "a0yQ3ltxcoc/BPIYhNDp0idOMF/jIRZVj+Pk++NhjVE=",
  "pyodide.asm.wasm": "pQ3RhD+AWgt8RbYQN+4Neybf6F7+DhjvlaNK0k5AH18=",
  "python_stdlib.zip": "FmEVNHJuXYrCvY+SZBCy3LjW9JqiSRNGNTO0V6IRXBY=",
  "pyodide-lock.json": "nEW5FgAadQ9BAvwodJTz6rIVkJx1NcYmog24D9YzPiw="
};

async function initialize() {
  const scriptResponse = await fetch("./calculator.txt");
  if (!scriptResponse.ok) throw new Error("The audit calculator could not be loaded.");
  const source = await scriptResponse.text();
  const assets = new Map(await Promise.all(Object.entries(digests).map(async ([name, digest]) => {
    const url = base + name;
    const response = await fetch(url, {integrity: "sha256-" + digest, credentials: "omit", referrerPolicy: "no-referrer"});
    if (!response.ok) throw new Error("Engine download failed.");
    return [url, new Blob([await response.arrayBuffer()], {type: response.headers.get("Content-Type")})];
  })));
  // Pyodide reads the verified runtime assets through fetch during startup.
  self.fetch = async (input) => {
    const blob = assets.get(String(input));
    if (!blob) throw new Error("Unrecognized runtime asset.");
    return new Response(blob);
  };
  for (const name of ["pyodide.js", "pyodide.asm.js"]) {
    const url = URL.createObjectURL(assets.get(base + name));
    try { importScripts(url); } finally { URL.revokeObjectURL(url); }
  }
  const py = await loadPyodide({indexURL:base});
  assets.clear();
  py.FS.writeFile("/home/pyodide/meta_scale_audit.py", source);
  py.runPython("import json, tempfile\nfrom pathlib import Path\nfrom meta_scale_audit import run_audit, render_html, AuditError");
  return py;
}
let engine;
self.onmessage = async ({data}) => {
  try {
    engine ??= await initialize();
  } catch {
    self.postMessage({error:"The Python engine could not load. Check your connection and allow cdn.jsdelivr.net, then try again.", restart:true});
    return;
  }
  self.postMessage({status:"Calculating monthly shares and checking your exports…"});
  const py = engine;
  const dir = py.runPython("tempfile.mkdtemp()");
  const paths = {};
  try {
    for (const [kind, files] of Object.entries(data)) {
      paths[kind] = [];
      for (const [index,file] of files.entries()) {
        const name = file.name.replace(/[^\w. -]/g, "_");
        const path = dir + "/" + kind + "-" + index + "-" + name;
        py.FS.writeFile(path, new Uint8Array(await file.arrayBuffer()));
        paths[kind].push(path);
      }
    }
    py.globals.set("inputs_json", JSON.stringify(paths));
    const result = py.runPython(`
def calculate(inputs):
    paths = {k: [Path(f) for f in files] for k, files in inputs.items()}
    try:
        summary = run_audit(paths["ads"], paths["placement"], paths["age"], next(iter(paths["formats"]), None))
    except (AuditError, ValueError, UnicodeError) as error:
        return json.dumps({"error": str(error)})
    return json.dumps({"html": render_html(summary, "Meta Scale Audit"), "summary": summary})
calculate(json.loads(inputs_json))
`);
    self.postMessage(JSON.parse(result));
  } catch {
    self.postMessage({error:"The audit could not read these exports. Use CSV files with a monthly breakdown and valid dates."});
  } finally {
    py.globals.delete("inputs_json");
    for (const name of py.FS.readdir(dir)) if (name !== "." && name !== "..") py.FS.unlink(dir + "/" + name);
    py.FS.rmdir(dir);
  }
};
