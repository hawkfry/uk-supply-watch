# UK supply watch

Public page: https://hawkfry.github.io/uk-supply-watch/

A watch index for UK food, prices, oil and gas stocks, and GB electricity. Higher scores mean more pressure. It does not measure local network loading or cover Northern Ireland’s power system.

[Electricity peaks](https://hawkfry.github.io/uk-supply-watch/#electricity) uses Elexon/BMRS [national demand](https://bmrs.elexon.co.uk/demand-forecast) divided by demand plus the corresponding headroom. Daily peaks use [surplus beyond operating reserves](https://bmrs.elexon.co.uk/surplus-forecast-and-margin); the nearer half-hours use [indicated margin](https://bmrs.elexon.co.uk/indicated-forecasts) on the national boundary, matched by forecast and settlement time. These are different measures, not a continuous series or a blackout probability. Only matched periods are drawn. The power score takes the most stressed period across the two windows. Watch starts at 90%, tight at 95% or less than 3 GW, and no surplus at 100%. These are dashboard thresholds, not official alerts. The oil and gas score no longer includes electricity.

`python3 publish.py --electricity` refreshes only power from a previously published full board, keeping the weekly timestamp intact. Run either publisher on a clean, synced main. It refuses unrelated local changes and unpublished commits. Run `python3 -m unittest discover -s tests` before publishing changes.

Update the public page from this Mac:

```
python3 publish.py
```

That refreshes the feeds, then pushes the page. GitHub usually shows the new numbers within a minute.

The local board is still http://127.0.0.1:8765 after `python3 server.py`.
