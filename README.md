# First Grade AI Tutor — Standalone QR Capture & Handwriting Recognizer

Standalone Phase 1 slice of the First Grade AI Tutor: pairs a desktop browser with a phone camera via short-lived HMAC-signed QR codes, evaluates handwritten paper work with the **Gemini Interactions API** (`gemini-3.1-flash-lite` default — fastest & cheapest), detects Grade 1 character reversals (`b/d`, `p/q`, `2/5`, `3/E`, `6/9`), links matching handwriting remediation drills, and persists sessions & evaluations in local **SQLite**.

## Quick Start

1. **Add your Gemini API key:**
   ```bash
   cp .env.example .env
   # Edit .env and set GEMINI_API_KEY=your_key_here
   ```
   Defaults to **`gemini-3.1-flash-lite`** (fastest & lowest cost; Free Tier available, ~\$0.08 per 100 worksheets on Paid Tier). You can also switch to `gemini-3.5-flash-lite` or `gemini-4-hydrogen` right in the UI dropdown to compare accuracy on any saved photo.

2. **Start the server:**
   ```bash
   python3 -m src.server --port 8000
   ```

3. **Allow phone access on home Wi-Fi (Fedora):**
   ```bash
   sudo firewall-cmd --add-port=8000/tcp
   ```

4. **Open `http://127.0.0.1:8000`**, scan the QR code with your phone, and photograph your handwritten work.

## Run Tests & Golden Handwriting Benchmark

```bash
# Offline unit + integration tests:
python3 -m unittest discover -s tests -v

# Live Golden Handwriting Benchmark with Gemini:
python3 tests/golden-handwriting-fixtures/run_benchmark.py --mode gemini --model gemini-3.1-flash-lite
```
