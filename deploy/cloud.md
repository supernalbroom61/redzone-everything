# Running the RedZone cloud

The cloud server is the RedZone brain run once for every subscriber. One shared feed polls the
scoreboards, and each account gets its own scores, fantasy follows and channel map. A subscriber's
Fire TV app connects **out** to the server over a WebSocket, so nobody needs to open ports at home.

```
phone browser ──https──▶  cloud server  ◀──wss── Fire TV app (RedZone)
                           (accounts, brain per user, Stripe)
```

## Run it

```bash
docker build -t redzone-cloud .
docker run -d --name redzone -p 127.0.0.1:8080:8080 -v rzdata:/data --env-file redzone.env redzone-cloud
```

Without Docker: `pip install -r requirements.txt && python -m redzone.cloud`.

Put HTTPS in front of it. Session cookies are marked `Secure` when `RZ_BASE_URL` starts with
`https://`, and the TV app only talks to `https://` and `wss://`. With Caddy:

```
redzone.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

Caddy passes WebSockets through on its own. With nginx, add `proxy_http_version 1.1;`,
`proxy_set_header Upgrade $http_upgrade;`, `proxy_set_header Connection "upgrade";` and
`proxy_read_timeout 1h;`.

## Settings (`redzone.env`)

| Variable | Meaning |
|---|---|
| `RZ_BASE_URL` | Public address, e.g. `https://redzone.example.com`. Used for links, Stripe redirects and the origin check. |
| `RZ_DATA_DIR` | Where accounts and each user's settings live (`/data` in Docker). Back it up. |
| `RZ_TRIAL_DAYS` | Free trial for new accounts (default 7). `0` means no trial. |
| `RZ_SIGNUP` | `open` (default) or `closed` (existing accounts only). |
| `PORT` | Listen port (default 8080). |
| `STRIPE_SECRET_KEY` | Stripe secret key (`sk_live_…` or `sk_test_…`). Without it, billing is off and the trial rules. |
| `STRIPE_PRICE_ID` | The price to sell (`price_…`). |
| `STRIPE_MODE` | `subscription` (monthly or yearly price) or `payment` (one-time **season pass**). |
| `RZ_SEASON_END` | For a season pass: the date it runs out, e.g. `2027-02-15`. |
| `STRIPE_WEBHOOK_SECRET` | Signing secret of the webhook below (`whsec_…`). |

## Stripe

1. Create a product and a price in the Stripe dashboard: a recurring price for a subscription, or a
   one-time price for a season pass (`STRIPE_MODE=payment`, plus `RZ_SEASON_END`).
2. Add a webhook endpoint `https://redzone.example.com/api/billing/webhook` with the events
   `checkout.session.completed`, `customer.subscription.created`, `customer.subscription.updated`
   and `customer.subscription.deleted`. Copy its signing secret into `STRIPE_WEBHOOK_SECRET`.
3. Turn on the Customer Portal (Settings → Billing → Customer portal) so people can cancel themselves.
4. Test with `sk_test_…` keys and card `4242 4242 4242 4242` before you switch to live keys.

## The TV app

Build the app with your server's address baked in:

```bash
cd android && ./gradlew assembleRelease -PrzCloudUrl=https://redzone.example.com
```

The release build is still signed with the debug key. Make your own upload keystore before you
send it to the Amazon Appstore or Google Play.

On the TV, the app shows **Sign in** and then a code. The subscriber opens
`https://redzone.example.com/link` on their phone and enters the code. From then on the app keeps
a connection to the server open and the brain drives that TV. Signing out on the TV, or removing the
TV on the account page, cuts the connection.

## Shared channel codes

The server also keeps the anonymous shared table of YouTube TV channel codes (README, "Channels that link
themselves"): `GET /api/yttv/table` and `POST /api/yttv/report`, no sign-in, rate limited, stored in
`yttv_shared.db` in the data folder (salted install-id hashes, channel keys, codes, times; no IPs). Home
installs use it when their `channel_sharing.url` is set to this server's address.

## Before you charge anyone

- **Sports data.** The free ESPN and league endpoints the brain polls are unofficial and not licensed
  for a paid product. Use a licensed feed (Sportradar, Genius Sports, Stats Perform…) for a paid
  service.
- **The name.** "RedZone" is an NFL trademark. Sell this under a different name.
- **ESPN private leagues** need the user's ESPN cookies. Don't collect them on the server; public
  leagues and Sleeper need no login.
- **App stores** review apps that use an accessibility service closely. Explain in the listing that
  it is used to read and press the streaming app's buttons on the user's own TV.
