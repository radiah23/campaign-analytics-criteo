# Which Ads Actually Deserve the Credit?

**Markov-chain multi-touch attribution on 16.5 million Criteo ad impressions, compared against last-touch attribution.**

![Python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-003B57?logo=sqlite&logoColor=white)
![pandas](https://img.shields.io/badge/pandas-150458?logo=pandas&logoColor=white)
![Streamlit](https://img.shields.io/badge/Streamlit-FF4B4B?logo=streamlit&logoColor=white)
![Plotly](https://img.shields.io/badge/Plotly-3F4F75?logo=plotly&logoColor=white)

Most companies give a sale's entire credit to the last ad a customer saw, even when several earlier ads helped. That rule quietly shapes budgets: campaigns that close sales look great, while campaigns that start journeys look useless. This project rebuilds every customer journey in the Criteo attribution dataset, models them as a Markov chain, and re-splits the credit for each conversion across every campaign on the path. A Streamlit dashboard then shows which campaigns are over- or under-credited by the old rule.

---

## The question

For each of 675 ad campaigns: **how much of the credit it gets under last-touch attribution has it actually earned**, and which campaigns should get more (or less) budget as a result?

## Approach

1. **Load** the raw Criteo file into SQLite (`scripts/convert_to_sqlite.py`). The file is streamed in chunks, so all 16.5M rows never have to sit in memory at the same time, and the result is indexed for the queries that follow.
2. **Rebuild journeys** (`scripts/markov_attribution.py`): one journey per conversion, not per user. The impressions that led to a given conversion (same `uid` and `conversion_id`) form a converted path such as `start → campaign A → campaign B → conversion`. Each user's impressions that were never followed by a conversion form one path ending in `→ null`. So a user who bought twice yields two journeys, and ads shown after a purchase aren't credited to it. Impressions are ordered by timestamp within each journey. That gives 6.51M journeys from 6.14M users, 438,730 of which end in a conversion.
3. **Fit a first-order Markov chain**: count transitions between campaigns and convert them to probabilities.
4. **Compute removal effects**: for each campaign, delete it from the graph and measure how much the overall probability of reaching `conversion` drops. A campaign's share of all removal effects is its fair share of credit.
5. **Baseline**: compute standard last-touch credit from the same paths.
6. **Compare**: for the 15 largest campaigns, the gap between the two methods is an index of over- or under-crediting.

## Key findings (top 15 campaigns)

"Top 15" means the 15 campaigns with the most credit under the Markov model. Percentages compare each campaign's Markov share of credit with its last-touch share.

- **14 of the 15 biggest campaigns get more credit under last-touch than the Markov model gives them**, so last-touch likely over-funds them. For one of them (29427842) the gap is under 1%.
- **Biggest hidden winner: campaign 5061834** gets about **12% more** credit under the Markov model and moves from **#14** under last-touch to **#8**. It is the only top-15 campaign that gains credit.
- **Most overrated: campaign 9100693** gets about **23% less** credit under the Markov model (#3 under last-touch, #4 under Markov). Campaign 9100692 is almost as overrated: about 23% less, falling from #10 to #14.
- **The top campaign, 10341182, stays #1 under both methods**, but its share drops by about 16%. The biggest campaigns lose share across the board, so credit is spread more evenly once earlier touchpoints count.
- **Just outside the top 15**, campaign 17686799 (#16 under Markov, #25 under last-touch) gets about **41% more** credit under the Markov model, a bigger gap than any campaign inside the top 15.

## Dashboard

`app.py` is a Streamlit app built for a non-technical marketing audience. It shows three headline metrics (over-credited campaigns, biggest hidden winner, most overrated campaign) and a diverging bar chart of the credit gap for each top campaign.

```bash
pip install -r requirements.txt
streamlit run app.py
```

The results CSVs are included in `data/`, so the dashboard runs without the raw data. The repo also includes a dev container config, so it opens and runs directly in GitHub Codespaces.

## Reproducing the attribution from raw data

```bash
# 1. Download the Criteo Attribution Modeling for Bidding dataset (~650 MB) into data/raw/
mkdir -p data/raw
curl -L -o data/raw/criteo_attribution_dataset.tsv.gz \
  https://huggingface.co/datasets/criteo/criteo-attribution-dataset/resolve/main/criteo_attribution_dataset.tsv.gz
# 2. Load it into SQLite → data/criteo.db
python scripts/convert_to_sqlite.py
# 3. Rebuild paths, fit the Markov chain, compute removal effects and the last-touch baseline
python scripts/markov_attribution.py   # writes the two results CSVs and data/run_summary.json
```

## Repository structure

```
├── app.py                         # Streamlit dashboard
├── scripts/
│   ├── convert_to_sqlite.py       # raw TSV → SQLite
│   └── markov_attribution.py      # paths, Markov chain, removal effects, last-touch baseline
├── data/
│   ├── markov_attribution.csv     # removal effect + attribution share per campaign (675 rows)
│   ├── last_touch_baseline.csv    # last-touch share per campaign (675 rows)
│   └── run_summary.json           # impression / journey counts shown in the app header
└── requirements.txt
```

## Limitations

- A first-order Markov chain only looks one step back; higher-order chains or Shapley-value attribution could capture longer interactions between campaigns.
- Removal effects measure contribution to conversion probability, not incremental revenue. Holdout experiments would be needed to confirm causal lift.
- 2,910 of the 435,810 conversion IDs (0.7%) appear under more than one `uid`, probably the same buyer on several devices. Each user's part is kept as its own converted journey, so those conversions are counted slightly more than once.
- The credit gap is a ratio of the two credit shares. It is only defined for campaigns that last-touch credits at least once, so a campaign that never closes a sale would not appear in the comparison chart.

## Author

**Radiah Khan** · [Portfolio](https://radiah23.github.io) · [LinkedIn](https://www.linkedin.com/in/radiah-khan/)

Data: Criteo AI Lab, *Criteo Attribution Modeling for Bidding Dataset*.
