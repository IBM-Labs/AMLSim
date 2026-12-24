# EarlyMule-TG changes to AMLSim

This fork of [IBM/AMLSim](https://github.com/IBM/AMLSim) generates the synthetic dataset for the EarlyMule-TG thesis (early money-mule detection on temporal transaction graphs). The thesis needs four things from the simulator: a laundering flow that spans several days, mule accounts that behave normally before they launder, money that moves through a cycle in time order, and mule typologies in which an intermediary both receives and forwards illicit money. The original code broke the first three and lacks the fourth, so it was changed as described below.

- **Base:** upstream commit `7338a4b` (2022-02-14, last upstream commit)
- **Branch:** `earlymule-fixes`
- **All changes at a glance:** [compare `7338a4b...earlymule-fixes`](https://github.com/Verzol/AMLSim/compare/7338a4b...earlymule-fixes)
- **License:** Apache License 2.0, unchanged. Modified source files carry a "Modified by EarlyMule-TG" header and an `EarlyMule-TG:` comment at each changed block.

## Summary

| # | Problem in the original output | Change | Before | After |
|---|---|---|---|---|
| 1 | Fan-in/fan-out alerts stretched over most of the simulation | Two lines removed in `FanInTypology.java`, `FanOutTypology.java` | median span 363 / 195 days | 9 / 8 days |
| 2 | Alert members often had no normal transactions at all | Member sampling in `scripts/transaction_graph_generator.py` | 41.2% of mule-like accounts had normal activity before the alert | 98.1% |
| 3 | Cycle relays sent money before receiving it | Parameter only: `schedule_id` 2 → 1 for cycle rows | 112 of 249 relays out of order | 0 of 266 |
| 4 | No typology where a hub both receives and forwards; fan-in/fan-out hubs are one-sided | New `LayeredMuleTypology.java` and four generator typologies (M1–M4) | 0 two-sided hubs outside cycles | 163 of 163 planned mules two-sided, 0 out of order (10K smoke run, with #5) |
| 5 | Accounts that send on several normal models run out of money mid-simulation and cannot take part in an alert | Optional initial-balance boost in the generator | 62–99% of accounts main of 2+ models drained | 0% |
| 6 | Normal accounts pay only fixed partners, so meeting a new partner reveals a mule | Optional redirect of a share of normal transfers to a random main account of a normal model (harder data) | 15.3% of regular account-days meet a new partner within 7 days | 39.5% at share 0.13, 79.6% at 0.55; same transfers as before at 0 |
| 7 | Mules forward exactly 90%, illicit amounts are small, and only mules pass money on within days | Optional per-member margin range and a legitimate `pass_through` typology (never SAR), repeated every few days (harder data) | forwarded share 0.90 for every mule; illicit median 148 against 551 normal | forwarded 0.63–0.93 (5th–95th percentile) at margin 5–40%; illicit median 485; 150 pass-through accounts forward 0.71–0.94 within 0–2 days |
| 8 | Mules never knew an upstream case member before the case, and no account takes part in two cases | Optional grooming transfers before a case and a second case for some mules (harder data) | 0 grooming transfers, one case per mule | 45.8% of layered mule-cases with a known upstream partner at share 0.4; 15 mules (7.6%) in two cases at share 0.1 |
| 9 | Laundering alerts whose main account was groomed were written as non-SAR | Per-alert SAR flag and sticky account SAR flag in `AMLSim.java`, `Alert.java` | 218 of 574 laundering alerts non-SAR (`80K-harder-moderate`, 2026-12-01) | 0 on `10K-harder-test`; `10K-earlymule-mule` output unchanged |

Numbers come from the 10K configuration (12,043 accounts, 100 alerts), original vs. patched, same random seed.

## 1. Fan-in / fan-out start step

**Problem.** The generator gives every alert a window `[startStep, endStep]` of 5–20 days placed at a random point in the simulation. `FanInTypology` and `FanOutTypology` then overwrote `startStep` with a random step close to 0 but kept `endStep`. A fan-in alert planned for days 400–410 therefore ran from about day 0 to day 410. The median fan-in alert started on day 0 and lasted 363 days, so there was no early phase to detect.

**Before** (`FanInTypology.java`; `FanOutTypology.java` is the same with `numBenes`)
```java
int totalStep = (int)(endStep - startStep + 1);
int defaultInterval = Math.max(totalStep / numOrigs, 1);
this.startStep = generateStartStep(defaultInterval);  //  decentralize the first transaction step
```

**After**
```java
// EarlyMule-TG: removed `this.startStep = generateStartStep(defaultInterval)`.
// ...
```

**Why this is a bug and not a design choice.** `CycleTypology`, which uses the same "decentralize" idea, moves the whole window (`startStep` and `endStep` together). Only the fan classes move the start alone.

## 2. Alert members drawn from active accounts

**Problem.** `add_aml_typology()` picked alert members with `random.sample()` from all accounts in a bank. In the 10K run only 4,672 of 12,043 accounts make any transaction (many have a normal model that never fires), so 53.4% of alert accounts had no normal activity at all. That has two effects. A mule has no "normal → mule" transition to learn. And "has no normal transactions" alone almost reveals the label.

**Change.** Two helper methods were added, and all 17 `random.sample(self.bank_to_accts[...], k)` calls in `add_aml_typology()` now call `_sample_active_members(...)` instead:

```python
def _sample_active_members(self, candidates, num):
    pool = sorted(candidates)
    active = [a for a in pool if self._has_reliable_normal_activity(a)]
    if len(active) >= num:
        return random.sample(active, num)
    # fallback: take all active accounts, fill up with the rest
    ...

def _has_reliable_normal_activity(self, acct):
    for nm in self.g.node[acct].get('normal_models', []):
        if nm.is_main(acct) or nm.type not in ("fan_in", "fan_out"):
            return True
    return False
```

**Why this rule.** Measured on the original 10K run, an account transacts in about 99% of cases if it is the main account of any normal model or a member of a single, forward, mutual or periodical model. It transacts in only about 39% of cases if it is only a non-main member of a fan-in or fan-out normal model, because the Java fan-out model sends to the account's beneficiary list, not to the model members.

**Side effect to keep in mind.** After the change, alert accounts have *more* normal transactions than the average active account (median 123 vs. 4). The thesis therefore evaluates only on accounts with regular normal activity, where the gap disappears (median 115–120 vs. 107).

## 3. Cycle transactions in time order

**Problem.** Cycle alerts in the sample parameter files use `schedule_id = 2` (`UNORDERED`): each hop gets a random day, so a relay can send money before it has received it.

**Change.** No code change. In `paramFiles/*-earlymule*/alertPatterns.csv` the cycle rows use `schedule_id = 1` (`RANDOM_INTERVAL`). `CycleTypology.setParameters` uses the same code path for both values but sorts the steps only for `1`.

## 4. Layered mule typologies (M1–M4)

**Problem.** The thesis plan needs four mule typologies: fan-in then fan-out (M1), a relay chain (M2), collection to a single exit (M3) and collection, relay and dispersal (M4). The original fan-in and fan-out models only generate one side at the hub, `stack` never sends from its middle layer (only the main account triggers transactions) and its transfers are not marked as SAR, and `gather_scatter` holds the money until the window midpoint.

**Change.** One generic Java model, `LayeredMuleTypology` (model ID 9), and four generator typology names that only differ in layer sizes (`LAYER_SIZES` in the generator):

| Name | Layers for n accounts | Plan |
|---|---|---|
| `mule_fan_in_out` | ⌊(n−1)/2⌋ sources → 1 mule → the rest as exits | M1 |
| `mule_relay_chain` | 1 source → n−2 mules in a chain → 1 exit | M2 |
| `mule_collect_exit` | n−2 sources → 1 collector → 1 exit | M3 |
| `mule_collect_disperse` | s sources → 1 collector → k relays → k exits, k = max(2, ⌊(n−1)/3⌋) | M4 |

Consecutive layers are linked all-to-all when either has one account, otherwise one-to-one by position. The generator writes three new columns to `alert_members.csv`: `layer` (−1 for the original typologies), `minDwell`, `maxDwell`. `alertPatterns.csv` may carry `min_dwell` / `max_dwell`; the original typologies ignore them.

**Simulation rules.**
- Sources send `[min_amount, max_amount]` on a random day of the source window (`period`). A source with less than `min_amount` waits a day until the window closes.
- A mule forwards only after all its planned inflows have fired, so no mule sends before it receives. Each outgoing transfer waits a dwell drawn from `[min_dwell, max_dwell]` days; 0 means the same day.
- A mule forwards the illicit amount it received minus `margin_ratio`, split with random weights, never more than its balance. Unlike `CycleTypology`, which sizes each hop from the sender's balance, the mule does not pass on its own normal funds, and no transfer exceeds the sender's balance, so the balance columns of `tx_log.csv` do not reveal illicit transfers.
- The generator reserves `max_dwell` days per mule layer after the source window, so every hop stays inside `[startStep, endStep]`.

**Checks.** `conf_10K-earlymule-mule.json` (20 alerts per new typology, plus 20 cycle, 10 fan_in, 10 fan_out; balance boost of section 5 on):
- 0 illicit transfers outside the planned edges; 0 mules with an outflow before their first inflow; 38 of 163 forward on the day they receive.
- 163 of 163 planned mules have both an illicit inflow and an outflow, each passing on exactly 90% of what it received. 1 of 229 sources never reaches `min_amount` in its window.
- Without the boost, 148 of 163: the other 15 sat on drained accounts (section 5).
- Two runs with the same seed give byte-identical outputs. No account belongs to two alerts.
- Re-running `conf_10K_earlymule.json` gives byte-identical `tx_log.csv`, `transactions.csv` and `alert_transactions.csv`; `alert_members.csv` only gains the three columns.

## 5. Initial balance of accounts with several normal models

**Problem.** Every normal model sends from its main account, sized from the balance. An account that is main of several models sends on several schedules and runs out of money. In `conf_10K_earlymule.json`, accounts main of 2, 3 and 4 models fall below a balance of 100 in 85%, 62% and 99% of cases, at a median of day 527, 494 and 321; accounts main of one model do so in 4% of cases, mostly after day 600. An alert member on a drained account cannot pass on money (the 3 silent fan_out alerts of the 80K run, and 15 of 163 layered mules before this change).

**Change.** Optional `graph_generator.boost_balance_min_main_models` in `conf.json`. When set to `k`, every account that is main of at least `k` normal models gets its initial balance multiplied by `n_main + 1` (`boost_drain_prone_balances()`, called after the normal models are built). The multiplier covers the 90th percentile of the measured burn rate over 720 days with a 25% margin.

**Why not exclude these accounts from alerts instead.** That was tried first. It completes every alert, but mules then never come from accounts that send a lot, and among accounts with at least 20 normal transactions the normal outgoing count separates mules with ROC-AUC 0.67 (0.53 before). The boost applies to every account, alert member or not, and leaves those scores at 0.47–0.55.

**Side effect.** The initial balance now tracks how many normal models an account sends on, so it correlates with activity: over all accounts its ROC-AUC against mule candidates rises from 0.51 to 0.64. Among accounts with at least 20 normal transactions it stays at 0.49. Activity counts alone already reach 0.92 over all accounts, so the evaluation population has to be restricted either way.

## 6. Normal transfers to new partners (harder data)

**Problem.** Normal models pay the same partners on a fixed schedule, so a transfer with a never-seen counterparty almost only happens to mules. The thesis's harder data needs normal accounts that also meet new partners (EarlyMule-TG `docs/data_spec.md` section 12, change 1).

**Change.** `AbstractTransactionModel.makeTransaction(step, amount, orig, dest)`, the path of every normal model, replaces the receiver with a main account of a normal model, drawn with probability `new_partner_share`, read from an optional `"earlymule"` block of `conf.json` by `SimProperties`. `AMLSim.getRandomAccount` draws the account from the pool that `loadNormalModelsFile` fills with each model's main account. Typologies are never redirected, and no random number is drawn when the share is 0.

**Rejected first version.** One extra model per account that sends to a random account at a weekly rate. Dormant accounts then became active too: the 10K run grew from 0.24 to 2.1 million transfers at 1.5 a week, and nearly every account would join the regular population.

**Check (10K run, 2026-11-30).** Share of regular account-days with a new partner in the previous 7 days: 15.3% without the change, 39.8% at share 0.2, 50.1% at 0.3, 79.1% at 0.7, with the number of transfers unchanged (241,900 to 242,118). With the block absent, `transactions.csv` is identical to the earlier 10K run.

**Pool fix (2026-12-10).** The first version drew the receiver from all accounts. On the 80K hard level dormant accounts then received enough redirected transfers to join the regular population without sending (15.4K to 26.9K regular accounts, 26% with fewer than 5 outgoing transfers), and the outgoing count alone separated mules (ROC-AUC 0.60). The pool is now the main accounts of the normal models (14,251 on the main dataset, all of them regular). Recalibrated on the 10K test run: 39.5% at share 0.13, 44.1% at 0.16, 73.5% at 0.45, 79.6% at 0.55, 84.5% at 0.65. With the block absent, `10K-earlymule-mule` is still byte-identical (`transactions.csv`, `alert_transactions.csv`, `sar_accounts.csv`).

## 7. Variable forwarding and legitimate pass-through (harder data)

**Problem.** Every layered mule keeps the global `margin_ratio` (10%), so it forwards exactly 90% of what it received, and source transfers of 100–200 are smaller than normal ones. No normal account receives from several partners and passes most of it on within days, so that behaviour alone marks a mule (EarlyMule-TG `docs/data_spec.md` section 12, changes 2, 3a and 3b).

**Change.**
- `alertPatterns.csv` takes four optional columns: `min_margin`, `max_margin` (share an intermediary keeps, drawn per member by the generator) and `min_gap`, `max_gap` (days between repeats). Empty cells keep the original behaviour.
- The generator writes the drawn share in a new `margin` column of `alert_members.csv`; `AMLSim.loadAlertMemberFile` passes it to `LayeredMuleTypology.setMemberMargin`, and members without one use the global margin.
- New generator typology `pass_through` (Java model of the layered typologies): 3–8 senders pay one account, which forwards to 1–3 receivers. It is never SAR, and the same accounts repeat the episode every `min_gap`–`max_gap` days until the simulation ends, each episode with its own alert id. EarlyMule-TG drops these alerts when it reads the ground truth, so their transfers count as normal ones.

**Check (10K run `10K-harder-test`, moderate level, 2026-11-30).** 130 laundering alerts and 150 pass-through accounts with 2,545 episodes (18,973 of 260,641 transfers). Mules forward 0.63 / 0.79 / 0.93 of their illicit inflow (5th / 50th / 95th percentile; 0.90 for every mule before). Pass-through accounts forward 0.71 / 0.83 / 0.94 within 0–2 days. Median illicit amount 485 against 551 for normal transfers (148 before). Ground truth: 319 mule candidates, none from a pass-through episode, no missing milestone.

## 8. Grooming before a case and reused mules (harder data)

**Problem.** An upstream case member pays a mule only during the case, so the illicit inflow always comes from a new partner; and every mule takes part in exactly one case (EarlyMule-TG `docs/data_spec.md` section 12, changes 4a and 4b).

**Change.**
- `alertPatterns.csv` takes `groom_share` and `reuse_share`. For a layered case, each intermediary is picked with probability `groom_share` for grooming and with `reuse_share` for a second case; `min_gap`, `max_gap` give the days between the end of the first case window and the start of the second.
- `add_grooming` writes 1–3 transfers from a member of the layer above to the mule, in the 30 days before the case window. Each is a two-layer `grooming` alert, never SAR, which EarlyMule-TG drops when it reads the ground truth, so the transfers count as normal and the mule's onset does not move. `LayeredMuleTypology` now accepts two layers.
- `add_reused_cases` builds the second case of the same typology with new other members and the mule in the first mule slot; a case that would run past the simulation is skipped, and second cases are not reused again.

**Check (10K run `10K-harder-test`, 2026-11-30).** 133 grooming transfers for 66 mules; 45.8% of the 212 layered mule-cases had a transfer from an upstream member before their onset. 15 of 16 picked mules got a second case (one would have run past the end); they are 7.6% of the 197 layered mules, because second cases bring new mules of their own; 15 to 34 days lie between a first completion and the second onset. Ground truth: 378 mule rows for 363 mules.

## 9. SAR flag of alerts with grooming (harder data)

**Problem.** The simulator set each account's SAR flag from every `alert_members.csv` row it read, so the last row won, and an alert was SAR when its main account was. A grooming alert (never SAR) lists the mule as its main account and comes after the cases in the file. So a groomed mule that was the main account of its laundering case turned that case non-SAR: in the first `80K-harder-moderate` run 218 of 574 laundering alerts (1,325 transfers) carried `is_sar = false`, and the EarlyMule-TG label audit failed. The account flag also drives cash models and edge parameters, so those mules behaved like normal accounts there.

**Change.** `Alert` keeps its own SAR flag from its member rows; `Alert.isSAR` reads that flag instead of the main account's. An account stays SAR once any of its rows is SAR. When every alert is SAR, as in all runs before the harder data, both rules give the old result.

**Check (2026-12-07).** `10K-harder-test`: label audit passes (846 illicit transfers, all SAR). `10K-earlymule-mule` rerun: `transactions.csv`, `alert_transactions.csv`, `sar_accounts.csv` byte-identical; `accounts.csv` differs only in the Faker name and address columns, which are not seeded.

## Configurations added

| File | Accounts | Alerts | Notes |
|---|---:|---:|---|
| `conf_10K.json` | 12,043 | 100 | Original `paramFiles/10K`; the copy inside that folder lacks `normal_models`, `sar_interval`, `sar_balance_ratio` |
| `conf_10K_earlymule.json` | 12,043 | 100 | `paramFiles/10K-earlymule`, cycle `schedule_id = 1` |
| `conf_80K-earlymule-a100.json` | 96,344 | 100 | 10K-earlymule accounts and normal models ×8 |
| `conf_80K-earlymule-a200.json` | 96,344 | 200 | Same, 200 alerts; the thesis dataset until 2026-11-03 |
| `conf_10K-earlymule-mule.json` | 12,043 | 120 | 10K-earlymule accounts; smoke test of the layered mule typologies, balance boost on (`k = 2`) |
| `conf_80K-earlymule-mule.json` | 96,344 | 500 | 80K-earlymule-a200 accounts and normal models; 150 M1, 50 M2, 150 M3, 50 M4 alerts (about 150 mules each), 40 cycle, 30 fan_in, 30 fan_out; balance boost on (`k = 2`); the thesis dataset from 2026-11-03 |

Alert mix in the 10K-earlymule and 80K-earlymule-a100/a200 sets: 30% fan_in, 30% fan_out, 40% cycle.

**`80K-earlymule-mule` checks** (2026-11-03, seed 0): 621 of 621 planned layered mules have both an illicit inflow and an outflow; 2,373 of 2,377 planned edges occur (the rest belong to sources that never had `min_amount`); 0 unplanned illicit edges; 0 layered mules send before they receive, 96 forward on the day they receive. 619 mules pass on 90% of what they received; 2 pass on 22% and 50%, because they held under 150 before the illicit inflow and a normal transfer the next day took most of it. 942 mule candidates in total (321 cycle, 170 M4, 151 M2, 150 M1, 150 M3; 0.98% of accounts). Output files have the same columns as `80K-earlymule-a200`. No illicit transfer exceeds the sender's balance; the `tx_log.csv` balance columns differ from `old − amount` by float32 rounding (p99 0.03) equally for illicit and normal rows. 5,072 accounts got the balance boost. Run time on the WSL laptop: generator 3 min 13 s, simulator 53 s, converter 61 s.

## Run

Environment and build steps are in the EarlyMule-TG repository (`docs/setup.md`). With the environment ready:

```bash
mvn -q compile   # after changing Java code
python scripts/transaction_graph_generator.py conf_80K-earlymule-mule.json
bash scripts/run_AMLSim.sh conf_80K-earlymule-mule.json
python scripts/convert_logs.py conf_80K-earlymule-mule.json
```
