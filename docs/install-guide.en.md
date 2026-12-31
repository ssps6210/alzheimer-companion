<p align="center">
  <a href="安裝指南.md">繁體中文</a> · <b>English</b>
</p>

# Install Guide (step by step)

> Written for someone **comfortable with a computer but not an engineer**. Follow
> it in order; if you get stuck, the FAQ is at the bottom.
> Expect 30–60 minutes, most of it waiting for downloads.

---

## 0. Check your computer can run it

| | Minimum | Comfortable |
|---|---|---|
| **Graphics card** | NVIDIA **8GB VRAM** (RTX 3060 / 4060 / 2080…) | NVIDIA **12GB+** |
| **RAM** | 8 GB | 16 GB+ |
| **Free disk** | **30 GB** | **50 GB+ SSD** |
| **OS** | Windows 10 (2004+) / 11 | Windows 11 |

**No NVIDIA card?** Follow exactly the same steps: `install.ps1` notices and
installs the CPU voice instead. The family voice is still cloned and everything
still stays on your machine. It is just slower.

---

## 1. Two things to set up first (once each)

### 1.1 Install Python
Download **Python 3.10 or newer** from <https://www.python.org/downloads/>. During
setup, **tick "Add python.exe to PATH"** at the bottom.

> Miss that tick and you will later see "python not found". Reinstall and tick it.

### 1.2 Set up the AI (pick one)

**① A local model — the default. No key, and the conversation stays home.**
Install Ollama from <https://ollama.com>, then run one line in PowerShell:
```
ollama pull qwen3:4b-instruct
```

**② A cloud model — more nuanced replies, but the text is sent out.**
Go to <https://build.nvidia.com>, sign in, open any Nemotron model, click
**Get API Key**, and copy the `nvapi-…` string for step 2.4.

> You can set up both: if the local model isn't running it switches to the
> cloud automatically and tells you which one it used at startup. Any
> OpenAI-compatible provider works — see `conf.yaml`.

---

## 2. Install (once)

### 2.1 Download the project
On the GitHub page: green **Code** button → **Download ZIP** → unzip it wherever
you like (say `D:\alzheimer-companion`).

> If you use git, `git clone` is fine. Any folder works — the scripts locate
> themselves.

### 2.2 Open PowerShell in that folder
Open the unzipped folder, click the **address bar** in File Explorer, type
`powershell` and press Enter.

### 2.3 Run the installer
```
powershell -ExecutionPolicy Bypass -File install.ps1
```
It checks your environment and graphics card, installs the app and the voice
cloning (**several GB — expect 20–40 minutes**), copies the config files, and
pulls the local AI if Ollama is installed.

### 2.4 Add your key — only if you chose the cloud
Open `.env` in the folder with Notepad, find the `# NVIDIA_API_KEY=` line,
delete the leading `# `, paste the `nvapi-…` string after `=`, and **save**. Skip this for a local model.

### 2.5 Start it
Double-click **`一鍵啟動.bat`**. First start loads the models, about 1–2 minutes,
then two browser tabs open.

> 🔑 The first start prints the **family console password** in that window (and
> writes it to `.env` as `SETUP_PASSWORD`). When `/setup` asks, the username is
> `family` and the password is that string. Your browser remembers it after once.
> The console can read the elder's conversation history, so it is always locked;
> the elder's own screen needs no password.

✅ Done. The elder's screen is <http://localhost:8080/>.

### 2.6 Optional — switch language
Open `conf.yaml` and set `language: en` (or `zh-CN`). This changes the interface,
speech recognition and synthesis, the care guardrails and the persona together.
Restart to apply.

### 2.7 Optional — an elder who speaks Taiwanese Hokkien

The default speech model listens for Mandarin. For an elder who speaks Taiwanese (or mixes it
with Mandarin), set `asr.model` in `conf.yaml` to MediaTek's **Breeze-ASR-26** (Apache-2.0):

```yaml
asr:
  model: paulpengtw/faster-whisper-Breeze-ASR-26
  compute_type: int8_float16     # no GPU: device: cpu, compute_type: int8
```

It writes Taiwanese speech as Mandarin characters, which the AI understands; replies stay in
Mandarin for now. The first start downloads about 3 GB. Compare models on 20–30 real clips of
the elder first with `tools/asr_compare.py` (instructions at the top of the file), and add
family names and places to `asr.hotwords` if they are often misheard.

---

## 3. Set the family voice (important)

**No one's voice ships with this project** — you provide it:

1. Open <http://localhost:8080/setup> (opened automatically at start)
2. Find **① Set the companion voice**
3. Upload a **clear, quiet, 10–30 second** recording (wav / mp3 / m4a)

The recording must start with the person saying the consent sentence aloud —
the console shows you the exact wording. This is deliberate: the person speaking
is the person consenting, and nothing is set up without it.

4. Press **Set as companion voice** — it takes effect immediately

---

## 4. Put it on the elder's tablet

**Easiest — install the app:**

1. On the tablet, open [Releases](https://github.com/ssps6210/alzheimer-companion/releases)
   and download `elder-companion.apk`
2. Allow installing from unknown sources, then install
3. Open it. On the same WiFi it finds your computer by itself; otherwise scan the
   QR code shown in the family console, or paste the address

The app handles the microphone permission natively, so there is nothing to
configure.

**Or use the browser** (no app): open `http://<your computer's IP>:8080` in
Chrome on the tablet — the IP is shown in the launcher window. For the microphone
to work over plain http you need a one-time setting: `chrome://flags` → search
"insecure" → **Insecure origins treated as secure** → add
`http://<your IP>:8080` → Enabled → Relaunch. Then use Chrome's "Add to Home
screen" so it opens like an app.

---

## 5. FAQ

**"python not found" when running install.ps1**
Python isn't installed, or "Add to PATH" wasn't ticked. Reinstall with that
ticked, **open a new PowerShell**, and try again.

**You have an NVIDIA card but install.ps1 says you don't**
Update your graphics driver from GeForce's site (it ships `nvidia-smi`), then run
install.ps1 again. Or just carry on: the CPU voice is still cloned, only slower.

**It works, but the voice is generic rather than the family member's**
Either the voice isn't set yet (do section 3), or the cloning service is still
loading — give it a minute or two.

**The tablet button does nothing / no microphone prompt**
Tablet and computer must be on the **same WiFi**. In a browser you need the
`chrome://flags` setting in section 4; the app doesn't. The permission prompt
appears when the button is **pressed**, not when the page opens.

**Downloads are taking forever**
Normal. PyTorch plus the models is several GB. Leave it running.

---

Still stuck? Open an **Issue** on this repository, or read the
[architecture notes](architecture.md).
