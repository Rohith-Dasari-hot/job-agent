# Job agent

Checks public job feeds about every 10 minutes and sends new early-career software
roles (India, or remote open to India) to Telegram.

## Setup
1. In Telegram, message @BotFather, send /newbot, copy the token.
2. Send any message to your new bot, then open
   https://api.telegram.org/bot<TOKEN>/getUpdates and copy "chat":{"id":...}.
3. Register at https://developer.adzuna.com for an app id and key (wider India coverage).
4. Create a public GitHub repo (10-minute runs would exceed the free minutes of a private one;
   secrets stay hidden, but the code and state.json are visible) and upload these files, keeping the
   .github/workflows/jobs.yml path (it is a hidden folder).
5. Repo Settings > Secrets and variables > Actions: add TELEGRAM_BOT_TOKEN,
   TELEGRAM_CHAT_ID, ADZUNA_APP_ID, ADZUNA_APP_KEY.
6. Actions tab > job-agent > Run workflow. Read the log: each feed shows OK or FAIL.

## Naukri (through its alert emails)
1. On Naukri, create job alerts (https://www.naukri.com/alert/custom) sent to your Gmail.
2. Turn on Google 2-Step Verification, then create an App Password.
3. Add secrets GMAIL_ADDRESS and GMAIL_APP_PASSWORD. The script opens the inbox read-only
   and reads only mail from naukri.com from the last 2 days. An App Password gives full
   mail access, so keep it only in Secrets and revoke it if you stop using the agent.
If the log shows "naukri: 0 jobs" although alert emails are there, the email layout or
sender differs from what the script expects.

## Tuning (config.json)
- max_age_hours: ignore openings older than this
- include / exclude: title words
- max_experience_years
- greenhouse / lever / ashby: company names from their careers page URL, e.g.
  jobs.lever.co/NAME. The starter names are unverified; remove any that FAIL.

## Limits
- LinkedIn is not included. Naukri arrives only as often as Naukri emails you.
- GitHub may delay scheduled runs.
- Up to 20 alerts per run; the rest follow on later runs, but jobs from the
  6-hour and 1-hour feeds wait for that feed's next check.
- Run locally with `python job_agent.py` to print matches instead of sending them.
