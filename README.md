# Zora Price Stepper

A local Python 3.10+ HTTP service for individual USDC spot pairs. Each schedule moves a maximum purchase price and a minimum sale price toward independent targets. Values use exact decimals. The service holds no exchange credentials and submits no orders.

## Run locally

In a terminal inside the repository, start the service and keep the same shell for the example requests.

```sh
export STEPPER_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
python3 server.py &
base=http://127.0.0.1:8080/limits/ZEC-USDC
auth="Authorization: Bearer $STEPPER_TOKEN"
curl -sS -X PUT -H "$auth" -H 'Content-Type: application/json' "$base" \
  -d '{"max_buy":"99","min_sell":"101","target_max_buy":"100","target_min_sell":"100.50","step":"0.05","interval":10}'
curl -sS -H "$auth" "$base"
```

These are fictional example limits. The first move occurs after ten seconds. Set PORT and STEPPER_DB to change the port and SQLite file. Use a single process per database. Schedules use elapsed wall time including downtime. Keep the token private.

## Change targets or disable a schedule

An update starts from the currently calculated limits and restarts the interval timer. A repeated initial creation returns an error to prevent an unintended jump.

```sh
curl -sS -X PUT -H "$auth" -H 'Content-Type: application/json' "$base" \
  -d '{"target_max_buy":"98","target_min_sell":"102","step":"0.10","interval":15}'
curl -sS -X DELETE -H "$auth" "$base"
```

## Bot integration

Use the top-level max_buy and min_sell strings in the authenticated GET response as order eligibility constraints. Compare each proposed bid or ask after exchange tick rounding. Keep the exchange book as the market reference. Reject bids above max_buy and asks below min_sell. Skip new quotes if the response is stale, unavailable or for another pair. Handle cancellation and fill reconciliation in the bot. Deleting a schedule only removes its limits from this server. Protective exits need their own independent controls.

The endpoint returns JSON and requires separate integration with Crypto Tab or Hummingbot. No bot deployment is included. GET /health reports process availability. Run the tests with `python3 -m unittest -v`.

## Paper evaluation

The included paper.py adapter can read limits directly. Supply the observed best bid, ask, product price increment, local receipt time in Unix milliseconds and fee estimates in whole basis points. Round fee estimates up. The example below uses synthetic data, including example fees. Run it in the shell used above with an active schedule.

```sh
python3 - <<'PY'
import os, time
from paper import assess, get_limits
limits = get_limits(os.environ["STEPPER_TOKEN"])
book = dict(pair="ZEC-USDC", timestamp_ms=time.time_ns() // 1000000,
            bid="100", ask="100.01", price_increment="0.01",
            buy_fee_bps=10, sell_fee_bps=10)
print(assess(book, limits))
print(assess(book, limits, entry="100"))
PY
```

* Evaluate on each book update. Cache limits locally for up to two seconds from as_of_ms. Fetch outside the market data handler to avoid blocking. Future timestamps and stale data pause proposals.
* With no entry, the ask is a projected exit only. With a filled lot, pass its average entry price for the same pair. The adapter suppresses additional bids and rounds the exit up to cover both modeled fees and a 0.50% net target. This assumes quote-currency fees and excludes slippage, taxes and missed fills.
* A fresh bid at or below 90% of entry signals paper_stop even if limits are unavailable. A stale book suspends this check. This signal cannot guarantee an exit or limit realized losses. Run independent position monitoring.
* A pause means discard proposals. This project does not stream prices, simulate queue position, size trades, track balances, cancel orders or connect to an exchange. No settings have been optimized on live fills.
