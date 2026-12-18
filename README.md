# 6/45 Number Picker

Random 6-of-45 number generator. Numbers drawn in the most recent N weekly results get a lower weight
(log-shaped, with a floor). This is for fun only: every real draw is independent, so weighting does not change the odds.

- `index.html` — the game (GitHub Pages)
- `lotto_data.json` — recent results, updated weekly by GitHub Actions (`scripts/update_lotto.py`)
