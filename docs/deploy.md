# Put Lab Line on Railway

This runs Lab Line all the time, so your computer can be off. It costs about $5 a month ([pricing](https://docs.railway.com/pricing/plans)). Do the first real call through ngrok before this, so only one thing is new at a time.

Type keys only into `.env` or Railway, never into a chat.

## Set it up

1. Sign in at [railway.com](https://railway.com) with GitHub. Start a new project from the `conor1207/labline` repository. Railway [builds the Dockerfile](https://docs.railway.com/deploy/dockerfiles) by itself. The first attempt fails because the settings are missing.
2. In the service's settings, set the [region](https://docs.railway.com/deployments/regions) to **US East**. Do this before adding the disk.
3. Add a [volume](https://docs.railway.com/develop/volumes) to the service with the mount path `/data`.
4. Under **Networking → Public Networking**, click [**Generate Domain**](https://docs.railway.com/networking/public-networking). If it asks for a port, enter `8000`.
5. Under **Variables**, add:

   | Name | Value |
   |---|---|
   | `GEMINI_API_KEY` | your key |
   | `GEMINI_MODEL` | `gemini-3.5-flash-lite` |
   | `TWILIO_AUTH_TOKEN` | from the Twilio Console |
   | `PUBLIC_HOST` | the Railway domain, without `https://` |
   | `PHONE_HASH_KEY` | a new random value: `python -c "import secrets; print(secrets.token_hex(32))"` |
   | `PHONE_NUMBER` | your Twilio number |
   | `PORT` | `8000` |
   | `TRUST_PROXY` | `1` |

6. Under **Settings**, set the [healthcheck path](https://docs.railway.com/reference/healthchecks) to `/health`. Keep one replica and leave Serverless off, so calls are never waiting for it to wake.
7. Deploy. Open `https://<domain>/` in a browser.
8. In Twilio, set the number's "A call comes in" to `https://<domain>/twiml`, method POST.

## Check it

1. On the page, press **Link my phone**, then call and enter the code.
2. Close your computer, phone in and log a reading. Open the page on your phone or later: the reading is there on the computer that linked.
3. Redeploy from Railway, and check the reading is still there.
4. Guess a wrong run code 10 times in one browser, then open the home page from another network (your phone's mobile data) and check a right code still works there.

A redeploy takes the service down for a moment, because [a disk can't be shared between two copies](https://docs.railway.com/reference/healthchecks). Don't deploy while someone is on a call.

Keep `PHONE_HASH_KEY` the same: changing it unlinks every phone.
