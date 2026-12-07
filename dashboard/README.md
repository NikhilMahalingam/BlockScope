# BlockScope incident tickets

Each alert in Firestore becomes an open ticket in the dashboard. The website streams new tickets, report drafts and status changes to connected browsers. Staff can move tickets between **Open**, **In review** and **Resolved**. The queue shows the latest 100 alerts by arrival time. Ticket status and report drafts are stored on the original event document.

## Install Node.js on Windows

Use Node.js 22.12 or later. If PowerShell cannot find npm, install Node.js LTS and add its default installation directory to the current shell:

```powershell
winget install --id OpenJS.NodeJS.LTS --exact --source winget
$env:Path = "$env:ProgramFiles\nodejs;$env:Path"
node --version
npm.cmd --version
```

You can use `npm.cmd` for all npm commands below. Keeping this window open preserves any API key you already set for this session.

## Preview without credentials

Use Node.js 22.12 or later. From the repository root:

```sh
cd dashboard
npm ci
npm run demo
```

Open http://127.0.0.1:4173. Demo tickets contain sample reports. Status changes last until the demo server restarts.

## Receive live alerts

Use the [Pi setup](../README.md#store-alerts-in-firestore) to send alerts to Firestore. On the computer hosting the dashboard, install the Google Cloud CLI. Sign in with an identity that can read and update the event documents. Use the same project as the Pi.

```sh
gcloud auth application-default login
cd dashboard
npm ci
npm run build
npm start
```

Open http://127.0.0.1:4173. The server uses the default Firestore database. Alerts appear as soon as the Firestore listener receives them, including when an AI draft is still pending. The Firestore listener reconnects after errors.

If the listener exhausts its retries, run `npm run check:firestore` from the dashboard folder using the same environment as the server. It prints the target project, tests one read over HTTPS using the dashboard's Google credentials, then checks the live listener. If your Pi uses a different project, set `FIRESTORE_PROJECT_ID` to the value you pass to `main.py --firestore-project`.

## Enable AI report drafts

Use a dedicated BlockScope project in the OpenAI API platform. In [Data Controls](https://platform.openai.com/settings/organization/data-controls/visibility), open **Share inputs and outputs with OpenAI** and enable it for the BlockScope project only. Check for the complimentary daily token enrollment notice. Eligibility depends on the organization and model. OpenAI bills usage above the applicable quota at standard rates.

Create an [API key](https://platform.openai.com/api-keys) in that same project. After completing the build and Firestore setup above, run this from the dashboard directory in PowerShell:

```powershell
$key = Read-Host "Paste your OpenAI API key" -AsSecureString
$env:OPENAI_API_KEY = [System.Net.NetworkCredential]::new('', $key).Password
Remove-Variable key
npm start
```

The default model is `gpt-4.1-mini-2025-04-14`. Set `OPENAI_REPORT_MODEL` to override it. BlockScope sends the detection source, label, timestamp, and model evidence. The model drafts a summary, details for staff to verify, and an optional suggested response. Sensor detections are unverified, and staff decide what action to take. A single dashboard process handles reports one at a time and can draft reports for any of the latest 100 tickets missing one, including tickets already present at startup. Failed requests retry in the background.

## Enable Twilio SMS alerts

On the dashboard host, create an API key with permission to create messages and use a Twilio SMS sender for that account. Configure a recipient who has agreed to receive these texts. If the Twilio account is on a trial, verify the recipient in Twilio. [Twilio API keys](https://www.twilio.com/docs/iam/api-keys) · [Twilio Messages API](https://www.twilio.com/docs/messaging/api/message-resource#create-a-message-resource)

Create `dashboard/.env.twilio` locally with these settings. The local file is ignored by Git. Keep it private and fill in the values using your own Twilio console.

```dotenv
BLOCKSCOPE_SMS_ENABLED=1
TWILIO_ACCOUNT_SID=
TWILIO_API_KEY_SID=
TWILIO_API_KEY_SECRET=
TWILIO_FROM_NUMBER=
TWILIO_TO_NUMBER=
```

Use international format with a leading `+` for both phone numbers. From the dashboard directory, build the frontend and launch the server with the private configuration:

```sh
npm run build
node --env-file=.env.twilio server/index.js
```

New live alerts reaching Firestore while the dashboard server is running send a short, unverified-alert text. Existing alerts, synthetic events, and emulator events are skipped. A Firestore transaction records the attempt on the ticket to prevent repeats. Ticket details show whether Twilio accepted the request. For a failed or uncertain submission, check Twilio’s Messaging Logs before sending again. [Twilio message status](https://www.twilio.com/docs/messaging/guides/track-outbound-message-status)

## Give staff access

The server binds to loopback. For staff access, run the built site behind an HTTPS reverse proxy that requires staff authentication for every path, including the API and the event stream. Configure that proxy to preserve the public Host header, disable response buffering on `/api/alerts/live`, and keep streaming connections open. Set `DASHBOARD_ORIGIN` to the resulting public HTTPS origin, such as `https://blockscope.example.org`. Everyone authorized by that proxy can view and update tickets. For a private test, a staff member with SSH access can instead forward port 4173 from the dashboard host.

```sh
npm test
npm run build
```
