"""RedZone in the cloud: one server, many subscribers.

  accounts.py  users, passwords, sessions, TV sign-in codes, linked devices (SQLite)
  billing.py   Stripe checkout, customer portal, and the webhook that keeps plans up to date
  relay.py     the Fire TV app dials OUT to the server over a WebSocket; the server drives it through that
  hub.py       one shared game feed + one Engine per subscriber
  server.py    the web app: sign-in pages, the phone page/API (scoped to you), device linking, billing

Run it:  python -m redzone.cloud        (see deploy/cloud.md)
"""
