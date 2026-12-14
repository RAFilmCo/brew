# Setting up the skill and the endpoint

Roughly 45 minutes end to end. Order matters: the account step below is the one
people get wrong, and it is invisible until the very end.

## 1. Accounts (do this first)

Sign up at `developer.amazon.com` **with the same email as the Amazon account
the Echo is signed into**. A development-stage skill is only visible to its own
developer account. Two accounts means the skill builds fine, tests fine in the
console simulator, and never appears on the device.

Check the device: Alexa app > Devices > Echo & Alexa > *the device* > confirm the
account. On an Echo Show, Settings > Device Options > About.

## 2. Create the skill

Alexa Developer Console > **Create Skill**:

- Name: anything (only you see it)
- Model: **Custom**
- Hosting: **Provision your own** (this bridge is the backend)

Then Build > **Invocation Name**. Rules: lowercase, two or more words unless the
word is distinctive, no wake words, no "the". Default here is `my assistant`,
giving `"Alexa, ask my assistant …"` / `"Alexa, open my assistant"`.

## 3. Import the voice model

Build > Interaction Model > **JSON Editor** > paste `assets/interaction-model.json`
> Save > **Build Model** (takes a minute or two).

What is in it:

- `AskAssistantIntent` with an `AMAZON.SearchQuery` slot - the catch-all that
  passes free speech through to Claude.
- `BriefingIntent` - "brief me", "catch me up", handled with a fixed prompt.
- The required `AMAZON.Stop/Cancel/Help/Fallback/NavigateHome` intents.

`AMAZON.SearchQuery` slots **cannot** stand alone as a sample utterance; every
sample needs a carrier word (`"ask {query}"`, not `"{query}"`). The build fails
loudly if you forget.

## 4. Host the endpoint

The server needs a public HTTPS URL with a certificate Amazon trusts. Options,
best first:

| Option | Notes |
|---|---|
| Cloudflare Tunnel | Free, no open ports, stable hostname. `cloudflared tunnel --url http://localhost:8080` for a quick test, a named tunnel for permanent use. |
| Tailscale Funnel | Free, one command, `*.ts.net` cert. |
| Small VPS + Caddy | Most control; Caddy gets the certificate automatically. |
| ngrok | Fine for a first test. The free URL changes on restart, so you re-paste it into the console each time. |

Run it:

```bash
cd scripts
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp ../.env.example .env && $EDITOR .env
set -a; . ./.env; set +a
uvicorn bridge_server:app --host 0.0.0.0 --port 8080
```

Confirm `GET https://<host>/healthz` returns JSON from outside your network
before touching the console again.

For a machine that should always be up, run it under systemd (`Restart=always`,
`EnvironmentFile=`) or as a container. It is a single process with no database.

## 5. Point the skill at it

Build > **Endpoint** > **HTTPS**:

- Default Region: `https://<host>/alexa`
- Certificate: *"My development endpoint is a sub-domain of a domain that has a
  wildcard certificate from a certificate authority"* for Cloudflare Tunnel,
  Tailscale, or ngrok. Use the trusted-CA option for your own domain with a real
  certificate.

Copy the **Skill ID** (`amzn1.ask.skill.…`, shown at the top of the console or
under Endpoint) into `ALEXA_SKILL_ID` in `.env` and restart the server. Without
it, any skill on the internet that finds your URL can drive your assistant.

## 6. Turn it on and talk to it

Test tab > set the dropdown from *Off* to **Development**. That is the whole
enablement step - no certification, no store listing, no review.

On the device: `"Alexa, open my assistant"` then speak normally, or one-shot it
with `"Alexa, ask my assistant what's on my plate today."`

It also appears in the Alexa app under Skills & Games > Your Skills > **Dev**.

## The request/response contract

Amazon POSTs a JSON envelope; you return JSON within ~8 seconds:

```json
{ "version": "1.0",
  "session": { "user": { "userId": "amzn1.ask.account..." } },
  "context": { "System": { "apiEndpoint": "...", "apiAccessToken": "...",
                           "device": { "supportedInterfaces": { "Display": {} } } } },
  "request": { "type": "IntentRequest", "requestId": "...", "timestamp": "...",
               "intent": { "name": "AskAssistantIntent",
                           "slots": { "query": { "value": "what's on my plate" } } } } }
```

```json
{ "version": "1.0",
  "response": { "outputSpeech": { "type": "PlainText", "text": "..." },
                "card": { "type": "Simple", "title": "...", "content": "..." },
                "reprompt": { "outputSpeech": { "type": "PlainText", "text": "..." } },
                "shouldEndSession": false } }
```

Details worth knowing:

- `shouldEndSession: false` keeps the mic open, so the user can keep talking
  without saying "Alexa" again. A `reprompt` is required when it is false.
- **Progressive response**: POST to `{apiEndpoint}/v1/directives` with the
  `apiAccessToken` to say a holding line while you work. It does not extend the
  deadline - it only stops the silence feeling broken.
- **Echo Show display**: when `supportedInterfaces` contains `Display`, a
  `Display.RenderTemplate` / `BodyTemplate1` directive puts the answer on screen.
  Echo Show 1st gen supports this; a headless Echo does not, so it must be
  conditional.
- Signature verification is mandatory for a public endpoint and is implemented in
  `alexa_verify.py`. Amazon signs the **raw body** - verify before parsing, and
  never re-serialize first.
