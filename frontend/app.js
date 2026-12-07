"use strict";

const $ = (id) => document.getElementById(id);
const MAX_UPLOAD = 32 * 1024 * 1024;
const activeStates = new Set(["uploading", "queued", "processing"]);
let sample = null;
let sampleURL = null;
let recorder = null;
let microphone = null;
let recordTimer = null;
let stopTimer = null;
let pollTimer = null;
let currentJob = null;
let uploading = false;
let acquiringMic = false;
let recording = false;

function message(text, error = false) {
  $("message").textContent = text;
  $("message").classList.toggle("error", error);
}

function updateControls() {
  const busy = uploading || recording || acquiringMic;
  $("generate").disabled = busy || !sample || !$("song").value;
  $("voice-file").disabled = busy;
  $("clear-sample").disabled = busy;
  $("record").disabled = uploading || acquiringMic;
}

async function request(url, options = {}) {
  const response = await fetch(url, { ...options, cache: "no-store" });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "The local server could not complete this request.");
  return data;
}

function setSample(blob, name) {
  if (blob && (blob.size === 0 || blob.size > MAX_UPLOAD)) {
    message("Choose a nonempty audio file smaller than 32 MiB.", true);
    return;
  }
  $("sample-player").pause();
  $("sample-player").removeAttribute("src");
  if (sampleURL) URL.revokeObjectURL(sampleURL);
  sample = blob;
  sampleURL = blob ? URL.createObjectURL(blob) : null;
  $("sample").hidden = !blob;
  if (blob) {
    $("sample-player").src = sampleURL;
    $("sample-name").textContent = name;
  }
  updateControls();
}

function releaseMicrophone() {
  clearInterval(recordTimer);
  clearTimeout(stopTimer);
  microphone?.getTracks().forEach((track) => track.stop());
  microphone = null;
}

function stopRecording() {
  if (recorder && recorder.state !== "inactive") recorder.stop();
  releaseMicrophone();
}

async function startRecording() {
  if (recording) {
    stopRecording();
    return;
  }
  if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
    message("Microphone recording is unavailable in this browser. You can choose an audio file instead.", true);
    return;
  }
  acquiringMic = true;
  updateControls();
  message("Allow microphone access to start recording.");
  try {
    microphone = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false },
    });
    const mimeType = ["audio/webm;codecs=opus", "audio/mp4", "audio/ogg;codecs=opus"]
      .find((type) => MediaRecorder.isTypeSupported(type));
    recorder = new MediaRecorder(microphone, mimeType ? { mimeType } : {});
    const chunks = [];
    let recordingError = false;
    recorder.ondataavailable = (event) => { if (event.data.size) chunks.push(event.data); };
    recorder.onerror = () => {
      recordingError = true;
      message("Recording stopped unexpectedly. Try again or choose an audio file.", true);
      stopRecording();
    };
    recorder.onstop = () => {
      releaseMicrophone();
      recording = false;
      $("record-panel").classList.remove("recording");
      $("record-button-text").textContent = "Record again";
      $("record-time").textContent = "0:10";
      $("record-label").textContent = "Listen back, or give it another take.";
      if (!recordingError && chunks.length) {
        setSample(new Blob(chunks, { type: recorder.mimeType }), "Your microphone recording");
        message("Your recording is ready. Create your cover whenever you like.");
      }
      updateControls();
    };
    $("sample-player").pause();
    $("result-player").pause();
    recorder.start();
    recording = true;
    $("record-panel").classList.add("recording");
    $("record-button-text").textContent = "Stop recording";
    $("record-label").textContent = "Sing now. Recording stops after ten seconds.";
    message("");
    const started = performance.now();
    recordTimer = setInterval(() => {
      const remaining = Math.max(0, 10 - Math.floor((performance.now() - started) / 1000));
      $("record-time").textContent = `0:${String(remaining).padStart(2, "0")}`;
    }, 150);
    stopTimer = setTimeout(stopRecording, 10000);
  } catch (error) {
    releaseMicrophone();
    recording = false;
    message(error.name === "NotAllowedError"
      ? "Microphone access was declined. Enable it in your browser, or choose an audio file."
      : "Could not open the microphone. Check your input device, or choose an audio file.", true);
  } finally {
    acquiringMic = false;
    updateControls();
  }
}

function showJob(job) {
  currentJob = job.id;
  const labels = { uploading: "Uploading", queued: "In the queue", processing: "Creating your cover", completed: "Ready to listen", failed: "Needs another try" };
  const descriptions = {
    uploading: "Your recording is being saved.",
    queued: "Your song is in line. One cover runs at a time on this computer.",
    processing: "Converting the vocals and mixing your track. This can take several minutes.",
    completed: "Your voice. A fresh take. Press play.",
    failed: job.error || "Something went wrong. Please try again.",
  };
  $("status-badge").textContent = labels[job.status] || job.status;
  $("result-song").textContent = job.song_name;
  $("result-description").textContent = descriptions[job.status] || "";
  $("processing").hidden = !activeStates.has(job.status);
  $("result").hidden = job.status !== "completed";
  const resultPlayer = $("result-player");
  if (job.status === "completed") {
    if (resultPlayer.getAttribute("src") !== job.result_url) {
      resultPlayer.pause();
      resultPlayer.src = job.result_url;
    }
    $("download").href = job.result_url;
    $("download").download = `${job.song_name}-cover.mp3`;
  } else {
    resultPlayer.pause();
    resultPlayer.removeAttribute("src");
    resultPlayer.load();
  }
}

async function loadHistory() {
  const { jobs } = await request("/api/jobs");
  $("history").replaceChildren();
  $("empty-history").hidden = jobs.length > 0;
  for (const job of jobs) {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    const title = document.createElement("span");
    title.textContent = job.song_name;
    const status = document.createElement("span");
    status.textContent = job.status;
    button.append(title, status);
    button.addEventListener("click", () => watchJob(job.id));
    item.append(button);
    $("history").append(item);
  }
  return jobs;
}

async function watchJob(jobId) {
  clearTimeout(pollTimer);
  currentJob = jobId;
  try {
    const job = await request(`/api/jobs/${jobId}`);
    if (currentJob !== jobId) return;
    showJob(job);
    if (activeStates.has(job.status)) {
      pollTimer = setTimeout(() => watchJob(jobId), 2000);
    } else {
      await loadHistory();
    }
  } catch (error) {
    if (currentJob !== jobId) return;
    message(`Could not update the cover status: ${error.message} Retrying shortly.`, true);
    pollTimer = setTimeout(() => watchJob(jobId), 5000);
  }
}

$("record").addEventListener("click", startRecording);
$("song").addEventListener("change", updateControls);
$("voice-file").addEventListener("change", (event) => {
  const file = event.target.files[0];
  if (file) {
    message("");
    setSample(file, file.name);
  }
});
$("clear-sample").addEventListener("click", () => {
  setSample(null);
  $("voice-file").value = "";
  message("");
});
$("refresh").addEventListener("click", () => loadHistory().catch((error) => message(error.message, true)));
$("generate").addEventListener("click", async () => {
  if (!sample || uploading || !$("song").value) return;
  uploading = true;
  updateControls();
  message("Sending your recording to the local studio…");
  try {
    const job = await request(`/api/jobs?song_id=${encodeURIComponent($("song").value)}`, {
      method: "POST", headers: { "X-Cover-Request": "1", "Content-Type": "application/octet-stream" }, body: sample,
    });
    message("Your cover is queued. You can keep this page open or come back later.");
    showJob(job);
    watchJob(job.id);
    loadHistory().catch((error) => message(error.message, true));
  } catch (error) {
    message(error.message, true);
  } finally {
    uploading = false;
    updateControls();
  }
});

window.addEventListener("pagehide", () => {
  stopRecording();
  clearTimeout(pollTimer);
  if (sampleURL) URL.revokeObjectURL(sampleURL);
});

async function initialize() {
  try {
    const { songs } = await request("/api/songs");
    $("song").replaceChildren();
    if (songs.length) {
      for (const song of songs) {
        const option = document.createElement("option");
        option.value = song.id;
        option.textContent = song.name;
        $("song").append(option);
      }
      $("song").disabled = false;
      $("song-help").textContent = `${songs.length} ${songs.length === 1 ? "track" : "tracks"} in your local collection.`;
    } else {
      const option = document.createElement("option");
      option.textContent = "No songs yet";
      $("song").append(option);
      $("song-help").textContent = "Add audio files to the songs/ folder, then reload this page.";
    }
    updateControls();
    const jobs = await loadHistory();
    const recent = jobs.find((job) => activeStates.has(job.status)) || jobs[0];
    if (recent) watchJob(recent.id);
  } catch (error) {
    message(`Cannot reach the local studio. ${error.message}`, true);
  }
}

initialize();
