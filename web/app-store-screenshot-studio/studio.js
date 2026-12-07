"use strict";

const width = 1284, height = 2778;
const headlines = ["Plan your\nnext trip", "Pick your\nfirst stop", "Save your\nfavorites", "Map your\nroute", "Share your\nitinerary"];
const $ = selector => document.querySelector(selector);
const font = "bold 140px Arial, sans-serif";
const measure = document.createElement("canvas").getContext("2d");
measure.font = font;
const frames = headlines.map((headline, index) => {
  const card = $("#frame").content.firstElementChild.cloneNode(true);
  const title = "Frame " + (index + 1);
  card.querySelector("h2").textContent = title;
  const canvas = card.querySelector("canvas");
  canvas.setAttribute("aria-label", title + " preview");
  const field = card.querySelector("textarea");
  field.value = headline;
  field.setAttribute("aria-label", title + " headline (two lines)");
  field.addEventListener("input", update);
  const input = card.querySelector("input");
  input.setAttribute("aria-label", title + " screenshot");
  input.addEventListener("change", () => {
    if (input.files.length) load(frame, input.files[0]);
    input.value = "";
  });
  const frame = { card, canvas, field, image: null, request: 0, pending: false, issue: "" };
  $("#gallery").append(card);
  return frame;
});

async function load(frame, file) {
  const request = ++frame.request;
  frame.image = null;
  frame.issue = "";
  frame.pending = true;
  update();
  const url = URL.createObjectURL(file);
  try {
    const image = new Image();
    image.src = url;
    await image.decode();
    if (request === frame.request) frame.image = image;
  } catch {
    if (request === frame.request) frame.issue = "Choose a readable PNG, JPEG or WebP.";
  } finally {
    URL.revokeObjectURL(url);
    if (request === frame.request) frame.pending = false;
    update();
  }
}

function layout() {
  const layouts = frames.map(({field}) => {
    const lines = field.value.split("\n").map(line => line.trim());
    const metrics = lines.map(line => measure.measureText(line));
    const textHeight = metrics.reduce((sum, m) => sum + m.actualBoundingBoxAscent + m.actualBoundingBoxDescent, 0) + 12;
    let error = "";
    if (lines.length !== 2 || lines.some(line => !line)) error = "Enter two nonempty headline lines.";
    else if (metrics.some(m => m.actualBoundingBoxLeft + m.actualBoundingBoxRight > width - 140)) error = "Shorten the headline to fit.";
    return { lines, metrics, textHeight, error };
  });
  const top = 115 + Math.max(0, ...layouts.filter(l => !l.error).map(l => l.textHeight)) + 40;
  return layouts.map((item, index) => {
    const screenHeight = height - top - 120 - 12;
    const image = frames[index].image;
    const screenWidth = image ? Math.round(image.width * screenHeight / image.height) : 0;
    const wide = screenWidth + 12 > width - 140;
    return { ...item, top, screenHeight, screenWidth, wide };
  });
}

function draw(canvas, frame, item) {
  const context = canvas.getContext("2d");
  context.setTransform(canvas.width / width, 0, 0, canvas.height / height, 0, 0);
  context.fillStyle = $("#background").value;
  context.fillRect(0, 0, width, height);
  context.fillStyle = $("#ink").value;
  context.font = font;
  if (!item.error) {
    let y = item.top - 40 - item.textHeight;
    item.lines.forEach((line, i) => {
      const m = item.metrics[i];
      context.fillText(line, (width + m.actualBoundingBoxLeft - m.actualBoundingBoxRight) / 2, y + m.actualBoundingBoxAscent);
      y += m.actualBoundingBoxAscent + m.actualBoundingBoxDescent + 12;
    });
  }
  if (!frame.image || item.wide) {
    context.font = "48px Arial, sans-serif";
    context.textAlign = "center";
    context.fillText(frame.pending ? "Loading…" : "Screenshot preview", width / 2, height / 2);
    context.textAlign = "left";
    return;
  }
  const x = (width - item.screenWidth) / 2, y = item.top + 6;
  context.fillStyle = "white";
  context.beginPath();
  context.roundRect(x - 6, y - 6, item.screenWidth + 12, item.screenHeight + 12, 71);
  context.fill();
  context.save();
  context.beginPath();
  context.roundRect(x, y, item.screenWidth, item.screenHeight, 65);
  context.clip();
  context.imageSmoothingQuality = "high";
  context.drawImage(frame.image, x, y, item.screenWidth, item.screenHeight);
  context.restore();
}

function update() {
  const items = layout();
  let ready = 0;
  frames.forEach((frame, i) => {
    const item = items[i];
    const error = frame.issue || item.error || (item.wide ? "Choose a narrower portrait capture to fit this canvas." : "");
    frame.card.querySelector(".error").textContent = error;
    frame.card.querySelector(".single span").textContent = frame.image ? "Replace image" : "Choose image";
    if (frame.image && !error) ready++;
    draw(frame.canvas, frame, item);
  });
  $("#count").textContent = ready + " of 5 ready";
  $("#export").disabled = ready !== 5;
}

$("#batch").addEventListener("change", event => {
  const files = Array.from(event.target.files);
  event.target.value = "";
  if (!files.length) return;
  if (files.length > 5) {
    $("#status").textContent = "Choose up to five screenshots at once.";
    return;
  }
  $("#status").textContent = "";
  files.forEach((file, i) => load(frames[i], file));
});
["#background", "#ink"].forEach(id => $(id).addEventListener("input", update));

// PNGs are already compressed. Store them in one ZIP so one click downloads the set.
function zip(files) {
  const crcTable = Uint32Array.from({length: 256}, (_, value) => {
    for (let bit = 0; bit < 8; bit++) value = (value >>> 1) ^ ((value & 1) ? 0xedb88320 : 0);
    return value;
  });
  const locals = [], directory = [];
  let offset = 0, directorySize = 0;
  for (const [index, bytes] of files.entries()) {
    const name = new TextEncoder().encode(String(index + 1).padStart(2, "0") + ".png");
    let crc = 0xffffffff;
    for (const byte of bytes) crc = crcTable[(crc ^ byte) & 255] ^ (crc >>> 8);
    crc ^= 0xffffffff;
    const local = new DataView(new ArrayBuffer(30));
    local.setUint32(0, 0x04034b50, true);
    local.setUint16(4, 20, true);
    local.setUint16(12, 33, true); // DOS date, 1980-01-01.
    local.setUint32(14, crc, true);
    local.setUint32(18, bytes.length, true);
    local.setUint32(22, bytes.length, true);
    local.setUint16(26, name.length, true);
    locals.push(local.buffer, name, bytes);
    const central = new DataView(new ArrayBuffer(46));
    central.setUint32(0, 0x02014b50, true);
    central.setUint16(4, 20, true);
    new Uint8Array(central.buffer).set(new Uint8Array(local.buffer, 4, 24), 6);
    central.setUint32(42, offset, true);
    directory.push(central.buffer, name);
    offset += 30 + name.length + bytes.length;
    directorySize += 46 + name.length;
  }
  const end = new DataView(new ArrayBuffer(22));
  end.setUint32(0, 0x06054b50, true);
  end.setUint16(8, files.length, true);
  end.setUint16(10, files.length, true);
  end.setUint32(12, directorySize, true);
  end.setUint32(16, offset, true);
  return new Blob([...locals, ...directory, end.buffer], {type: "application/zip"});
}

$("#export").addEventListener("click", async () => {
  const main = $("main");
  main.inert = true;
  $("#status").textContent = "Rendering full-size PNGs…";
  try {
    const items = layout();
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const files = [];
    for (const [index, frame] of frames.entries()) {
      draw(canvas, frame, items[index]);
      const blob = await new Promise(resolve => canvas.toBlob(resolve, "image/png"));
      files.push(new Uint8Array(await blob.arrayBuffer()));
    }
    const link = document.createElement("a");
    link.href = URL.createObjectURL(zip(files));
    link.download = "app-store-screenshots.zip";
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 60000);
    $("#status").textContent = "Gallery exported as app-store-screenshots.zip.";
  } catch {
    $("#status").textContent = "The gallery could not be exported. Try downloading it again.";
  } finally {
    main.inert = false;
  }
});
update();
