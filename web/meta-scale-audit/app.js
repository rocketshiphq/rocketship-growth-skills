const byId = id => document.getElementById(id);
const kinds = ["ads", "placement", "age", "formats"];
const frame = document.querySelector("iframe");
let worker;
let links = [];
let frameObserver;

function showStatus(message, error = false) {
  byId("status").classList.toggle("error", error);
  byId("status").textContent = message;
}
function clearReport() {
  frameObserver?.disconnect();
  byId("result").hidden = true;
  frame.removeAttribute("srcdoc");
  links.forEach(url => URL.revokeObjectURL(url));
  links = [];
}
function showReport(result, sample) {
  byId("report-title").textContent = sample ? "Sample audit" : "Your audit";
  const downloads = [
    ["download-html", result.html, "text/html"],
    ["download-json", JSON.stringify(result.summary, null, 2), "application/json"]
  ];
  for (const [id, data, mime] of downloads) {
    const url = URL.createObjectURL(new Blob([data], {type:mime}));
    links.push(url);
    byId(id).href = url;
  }
  frame.onload = () => {
    const body = frame.contentDocument?.body;
    if (!body) return;
    frameObserver?.disconnect();
    frameObserver = new ResizeObserver(() => { frame.style.height = Math.ceil(body.getBoundingClientRect().height + 4) + "px"; });
    frameObserver.observe(body);
  };
  byId("result").hidden = false;
  frame.srcdoc = result.html;
  showStatus("Audit complete. " + result.summary.flags.length + " of 4 spend-mix checks flagged.");
  byId("result").scrollIntoView({block:"start"});
}
async function run(sample) {
  clearReport();
  byId("run").disabled = byId("sample").disabled = true;
  const finish = () => { byId("run").disabled = byId("sample").disabled = false; };
  const resetWorker = () => { worker?.terminate(); worker = undefined; };
  showStatus("Loading the audit engine…");
  try {
    const inputs = Object.fromEntries(kinds.map(kind => [kind, [...byId(kind).files]]));
    if (sample) {
      inputs.formats = [];
      await Promise.all(kinds.slice(0,3).map(async kind => {
        const name = kind + "_by_month.csv";
        const response = await fetch("sample/" + name);
        if (!response.ok) throw new Error("The sample files could not be loaded. Please try again.");
        inputs[kind] = [new File([await response.blob()], name)];
      }));
    }
    worker ??= new Worker("worker.js");
    worker.onmessage = ({data}) => {
      if (data.status) { showStatus(data.status); return; }
      finish();
      if (data.error) {
        if (data.restart) resetWorker();
        showStatus(data.error, true);
      } else {
        showReport(data, sample);
      }
    };
    worker.onerror = () => {
      resetWorker(); finish();
      showStatus("The audit engine stopped. Reload this page or try again.", true);
    };
    worker.postMessage(inputs);
  } catch (error) {
    resetWorker(); finish(); showStatus(error.message, true);
  }
}
byId("inputs").onsubmit = event => { event.preventDefault(); run(false); };
byId("sample").onclick = () => run(true);
