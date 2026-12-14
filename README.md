# Huddle <!-- stats: # Huddle Stats -->

A fantasy football stats database you run on your own computer. It downloads player stats, projections, injuries and trade values, keeps them up to date by itself, and gives you a browser app with tools for both **dynasty** and **redraft** leagues.

<!-- leagues-only -->
It can also **host your own fantasy league** for you and your friends (draft, lineups, waivers, trades, weekly matchups and playoffs), scored from the same real NFL stats.
<!-- /leagues-only -->

No API keys, no installs. You only need Python 3.9 or newer.

## Two versions

| | **Huddle Stats** | **Huddle Leagues** |
|---|---|---|
| Stats Database, rankings, player pages, team tiers, strength of schedule | ✓ | ✓ |
| Trade Calculator, Start / Sit, Waiver Wire, My Leagues (Sleeper), Portfolio | ✓ | ✓ |
| Live scoring during games | ✓ | ✓ |
| Host your own league: accounts, draft, lineups, trades, waivers, matchups, playoffs, in-season tournament, import from Sleeper | | ✓ |
| Desktop icon / address | **Huddle Stats**, <http://localhost:8766> | **Huddle**, <http://localhost:8765> |

Huddle Stats is the same app without the league hosting: no accounts, nothing to sign in to. Pick whichever you need. They install into separate folders with separate data, so you can have both and run them at the same time. <!-- stats: This is **Huddle Stats**: the same app as Huddle Leagues without the league hosting, so there are no accounts and nothing to sign in to. If you later want to host a league, download Huddle Leagues into its own folder; both can run at the same time. -->

## Start it

### Windows: one click

1. On GitHub, open **Releases** (on the right of the repository page), then **Latest builds**, and download **Huddle-Stats.zip** or **Huddle-Leagues.zip**. Right-click the ZIP and choose **Extract All**. Keep the folder somewhere permanent, like Documents, because the desktop icon points to it. (**Code > Download ZIP** also works: that's the full source, which runs as Huddle Leagues.) <!-- stats: 1. Right-click **Huddle-Stats.zip** and choose **Extract All**. Keep the folder somewhere permanent, like Documents, because the desktop icon points to it. -->
2. Double-click **Start Huddle.bat**. If Windows says "Windows protected your PC", click **More info > Run anyway**. You only have to do this once.
   - If Python isn't installed, the launcher installs it for you. This takes a minute or two and doesn't need admin rights.
   - Huddle opens in your browser, and a **Huddle** icon appears on your desktop. <!-- stats:    - Huddle Stats opens in your browser, and a **Huddle Stats** icon appears on your desktop. -->
3. From then on, just double-click the **Huddle** icon on your desktop. <!-- stats: 3. From then on, just double-click the **Huddle Stats** icon on your desktop. -->

Huddle runs quietly in the background, with no window, and keeps itself updated. Clicking the icon while it's already running just opens it in your browser again. To stop it, click **Quit Huddle** at the bottom of the sidebar.

**Updating from a ZIP download:** click **Quit Huddle** in the sidebar, download the new ZIP (the same version you have), and copy everything inside it into your Huddle folder, replacing the old files. Your data folder isn't touched. Windows may ask "Windows protected your PC" once more for the new launcher: click **More info > Run anyway**. The first start after an update takes a minute or two while Huddle imports any new stats.

**If Huddle won't open on Windows:** double-click **Troubleshoot Huddle.bat** in the Huddle folder. It runs Huddle in a visible window, so any error message stays on screen. Huddle also writes what it's doing to `data\huddle.log`.

### Mac / Linux

Double-click `start-mac-linux.sh`, or run:

```bash
python3 huddle.py
```

Your browser opens at <http://localhost:8765>. Leave the terminal window open while you use Huddle. Stop it with **Quit Huddle** in the sidebar, or Ctrl+C in the terminal. <!-- stats: Your browser opens at <http://localhost:8766>. Leave the terminal window open while you use Huddle Stats. Stop it with **Quit Huddle** in the sidebar, or Ctrl+C in the terminal. -->

The first start builds the database (about 30 seconds). After that it opens instantly, and while it's running it updates itself every 2 hours.

## What updates, and when

| Data | Source | Refreshed |
|---|---|---|
| Live box scores for this week (the stats fantasy points come from: yards, TDs, catches, turnovers, kicks) | Sleeper | Every minute while a game is on. Open pages update in place: the dashboard, the Stats Database, and league matchups, standings and tournament scores | <!-- stats: | Live box scores for this week (the stats fantasy points come from: yards, TDs, catches, turnovers, kicks) | Sleeper | Every minute while a game is on. Open pages, like the dashboard and the Stats Database, update in place | -->
| Weekly box scores (2 past seasons + this one) | Sleeper | Hourly during a game week; a finished week is locked in 4 days after its last game, once stat corrections are done |
| Projections for every remaining week | Sleeper | This week and next: hourly. Later weeks: daily |
| Players, teams, injuries, depth charts | Sleeper | Every 12 hours |
| Dynasty and redraft trade values (1QB and Superflex) | FantasyCalc | Every 6 hours, with a daily snapshot saved for value history |
| Trending adds and drops | Sleeper | Hourly |
| NFL schedule | Sleeper | Every 12 hours |
| Game venues, roof types, kickoff times and Vegas lines | nflverse games file | Every 6 hours |
| Weather forecast at kickoff for outdoor games this week | Open-Meteo (free, no key) | Every 2 hours |
| Past weekly projections (to tune Start/Sit) | Sleeper | Once per week, after it's played |
| Start/Sit model weights | Tuned by Huddle from all of the above | Automatically, whenever new games arrive |
| Advanced play-by-play metrics: EPA, success rate, CPOE, air yards, red-zone and end-zone looks, team efficiency | nflverse play-by-play (the nflfastR data RBSDM and NFL Savant are built on) | After games: checked hourly, downloaded only when nflverse publishes a new file, and never while games are being played. Past seasons once |
| Pressures, blitzes, bad throws, drops, broken tackles, yards before/after contact | Pro-Football-Reference, via nflverse's weekly mirror | Same as above |
| Separation, YAC over expected, rush yards over expected, time to throw, aggressiveness | NFL Next Gen Stats, via nflverse | Same as above |

So the basic scoring stats are live, and the advanced stats catch up once the games are over (nflverse usually posts play-by-play the night after a game). The Start/Sit model also waits until no games are on before it re-tunes. The sidebar shows **Live scoring** with a pulsing dot while games are on. Change the live refresh with `--live-every` (in seconds; `0` turns it off).

The **Update now** button in the sidebar runs a check right away.

To keep the database fresh even when the app is closed, schedule the headless updater, e.g. on Mac/Linux with `crontab -e`:

```bash
0 */3 * * * cd /path/to/huddle && python3 huddle.py update
```

## The tools

- **Dashboard**: the week at a glance. Top scorers from the last finished week, this week's games, the most added and dropped players, 30-day value risers and fallers, and an injury report.
- **Stats Database**: every player's season in one sortable, searchable table, with views for:
  - **Fantasy** and **Usage** (snap %, target share, air-yard share, WOPR)
  - **Passing**: EPA per dropback, success rate, CPOE, aDOT, deep %, time to throw, aggressiveness, pressure %, sack %, bad-throw %
  - **Rushing**: EPA per run, success rate, rush yards over expected, yards after contact, broken tackles, 10+ yard runs, 8-man boxes
  - **Receiving**: EPA per target, success rate, WOPR, RACR, YAC over expected, separation, drop %, passer rating when targeted
  - **Red zone**: red-zone and end-zone targets, red-zone and inside-5 carries
  - **Efficiency**: total EPA across passing, rushing and receiving

  Pick any span of weeks (one week, "last 3 weeks", weeks 2–5, the whole season) and/or only games against one **opponent** (e.g. every TE who played Minnesota). Every number, including ranks, shares, EPA and pressures, is recalculated for just those games. Filter by position, team and a minimum volume (dropbacks, carries, targets; it scales with the number of weeks), then stack your own filters on any stat (for example "EPA/target at least 0.3" and "Drop % at most 5"). Hover a column name for what it measures and where it comes from. CSV export includes every column.
- **Team Tiers**: offense vs defense EPA per play on one chart (the RBSDM / SumerSports-style tier chart), plus pass and rush EPA, success rates and pass rate over expected for every team, for the full season or the last 4 or 8 weeks.
- **Player pages**: weekly points chart colored by positional finish, snap-share and target-share trends, game logs, career table, all four trade values with history, and the upcoming schedule with matchup difficulty and projections.
- **Rankings**: dynasty or redraft, 1QB or Superflex, with tiers, 30-day trends, rookies-only and draft-pick filters, and a Buy/Sell signal that compares market price with actual production.
- **Compare Players**: up to four players side by side, with an overlaid weekly points chart.
- **Strength of Schedule**: fantasy points each defense allows to every position, and a heatmap of every team's remaining schedule (next 4 weeks, fantasy playoffs, or rest of season). Click any defense to see, game by game, every player at that position who faced it and what he scored, with a one-click jump into the Stats Database.
- **Trade Calculator**: values for your format, a consolidation premium so 2-for-1 deals are judged fairly, a fairness verdict, and suggestions for what to add to even it out.
- **Start / Sit**: two modes.
  - **My Sleeper team** imports your roster from any connected league, scores every player with that league's exact scoring, and builds the best lineup for your league's actual slots (FLEX, Superflex, etc.). It compares that lineup with the one you have set in Sleeper and tells you exactly which swaps to make. Players whose game has already kicked off are locked in place, and you can switch to any other team in the league to scout an opponent.
  - **Compare players** ranks any players you pick head to head.

  Every player gets Huddle's expected points, a floor-to-ceiling range, and boom and bust chances. Expected points blend Sleeper's projection, recent scoring and recent usage (targets, carries, red-zone looks, air yards), then adjust for the opponent, the Vegas implied team total, the weather forecast at kickoff, and injury designations (Questionable players keep 85% of their points, Doubtful 20%, Out/IR 0). Choose **Most points**, **Safe floor** (when you're favored) or **Chase ceiling** (when you're a big underdog).

  The weights are tuned automatically on every past week in the database and tested on a season the model wasn't tuned on; the "How Huddle makes these calls" panel shows the results, the weather effects it measured, and the boom/bust calibration.
- **Waiver Wire**: trending adds and drops; pick one of your leagues to see the best players actually available there, ranked by rest-of-season points over the last starter at each position.
- **My Leagues** (Sleeper): enter your username to get, for each league, power rankings with a contend/rebuild window, rosters with values and draft picks (trades included), weekly matchups with win odds, and a trade finder that builds offers from your roster that fit the other team's needs.
- **Portfolio**: your exposure to every player across all your leagues.
- **SQL Console**: query the raw database directly, with example queries and CSV export.

<!-- leagues-only -->
## Huddle Leagues: host your own league

Huddle can run a whole fantasy league, modeled on how Sleeper works, with the stats tools built in.

- **Accounts.** Each person makes an account (username and password) on the Huddle Leagues page. The first account is Huddle's admin and has to be created on the computer running Huddle; once accounts exist, only the admin can update data, quit Huddle or use the SQL Console. Nothing else on the site needs an account.
- **Create a league.** Pick the number of teams (4 to 16; with an odd number, one team has a bye each week), scoring (PPR, Half PPR, Standard, or tweak any scoring value), roster (standard, 3 WR, Superflex, no K/DEF, or your own slot counts), playoff teams, a re-seeded or fixed playoff bracket, an optional median game (everyone also plays the league median each week), and rolling, reverse-standings or FAAB waivers. Dynasty leagues get a taxi squad for first-year players and a rookie draft each year. You get an invite code to share. Open seats are filled by computer-managed teams when the draft starts.
- **Or import it from Sleeper.** Press **Import from Sleeper**, pick one of your linked Sleeper leagues (or paste a league ID) and Huddle shows what it will copy: scoring, roster spots, playoff format, waivers and FAAB, taxi and IR, trade deadline and median game. Then either:
  - **Mirror it as it is now**: every roster, record, FAAB balance, schedule, past lineup, traded pick and the playoff bracket so far, and keep playing here from the current week (or from the draft, if it hasn't happened yet).
  - **Settings and teams only**: same settings and team names, for a fresh draft, live or as a replay of a past season.

  Your own team is linked to you. Everyone else's team waits, unclaimed, until they join with the invite code and pick "This is me"; until then Huddle sets those teams' lineups and they can't be traded with. Nothing changes on Sleeper. What doesn't carry over: individual defensive player (IDP) slots, keepers, and two-week playoff rounds (each round is one week here).
- **Two ways to play.**
  - **Live**: this NFL season, from the next week that hasn't kicked off. Lineups lock at each game's kickoff, scores update every minute during games, waivers run Wednesday mornings, and each week is final once its games are done.
  - **Replay**: play a past season (2024, 2025, ...) with friends at your own pace. The commissioner presses **Play week N** to score the next week. Projections, rankings and available players only use what was known before that week, so nobody can peek at the results.
- **Draft.** Snake draft with a live board, best-available list ranked by value over replacement, autopick, and computer teams that draft for need. Traded picks and bonus picks show on the board.
- **In-season tournament.** The commissioner can add a tournament inside the regular season (Tournament tab), like the NBA Cup: a straight knockout bracket, or a group stage (everyone plays each team in their group once) followed by a short knockout. Tournament games are regular-season games: those weeks your matchup is your tournament opponent, and the result counts in the standings. Teams with a bye or already knocked out play each other. Higher score advances, a tie goes to the better seed, and seeding comes from the standings going in (or is random). The winner earns an extra pick at the end of a round of next season's draft: in a 10-team league that's the **2.11**. The pick shows up in the team's draft picks and on next year's draft board.
- **Next season.** When the season is over, the commissioner presses **Start the next season** on the league home. Same teams, owners and settings. Dynasty leagues keep their rosters and hold a rookie draft (worst finish picks first, champion last); redraft leagues draft from scratch. Bonus picks and traded future picks carry over, and the league keeps a record of past champions and tournament winners.
- **Your team.** Set your lineup slot by slot or press **Optimize** to start the best lineup by Huddle's Start/Sit model (expected points, range, boom/bust, weather and injury adjustments). Move injured players to IR, stash rookies on the taxi squad (dynasty), and drop players. Dynasty teams also see the draft picks they own for the next three years.
- **Players.** Every player in the league with his status (free agent, on waivers, rostered), points per game, last-3 average, rest-of-season projection and matchup. Add free agents, put in waiver claims (with FAAB bids), or jump to a trade for a rostered player. Player pages show which of your Huddle leagues he's in and whether he's available.
- **Trades.** Build an offer and Huddle shows a fairness verdict before you send it. Computer teams accept or reject on value; people accept or reject from their Trades tab. There's a trade deadline.
- **Matchups, standings and playoffs.** Weekly head-to-head matchups with projections, standings with points for/against, a playoff bracket (top seeds get byes when the number of playoff teams isn't a power of two; matchups are re-seeded each round, or follow a fixed bracket like Sleeper's default) and a league activity log.
- **The rest of Huddle works with your league too.** Huddle leagues appear in the scoring menu (every stat on the site re-scored with your league's settings), in Start/Sit's "My team" mode, in the Waiver Wire's available-players view, and in My Leagues' power rankings.
- **Commissioner tools.** Rename the league or teams, change the trade deadline and scoring, hand a team to the computer, make a new invite code, run waivers, or delete the league.
- **Sleeper-style API.** Hosted leagues are also served in Sleeper's API format under `/api/v1/` (for example `/api/v1/league/<id>/rosters` and `/api/v1/league/<id>/matchups/<week>`) for anyone who wants to build their own tools on top. You have to be signed in and in the league.

### Letting league mates in

Your league lives on the computer running Huddle, so league mates need to reach it, and that computer needs to stay on (with Huddle running) during the season.

- **Same Wi-Fi or home network:** start Huddle so other devices can connect, and it prints the address to share:

  ```bash
  python3 huddle.py --host 0.0.0.0
  ```

  On Windows, open a Command Prompt in the Huddle folder and run `"Start Huddle.bat" --host 0.0.0.0`. If Windows asks whether to allow Python through the firewall, allow it on private networks.
- **Over the internet:** use a free private network or tunnel such as Tailscale or Cloudflare Tunnel, which gives league mates a link to your computer without opening ports on your router.

Each person then creates their own account and enters the invite code.
<!-- /leagues-only -->

**Scoring:** the menu in the top bar switches every number on the site between PPR, Half PPR and Standard. Once you connect Sleeper, your leagues appear there too, and Huddle re-scores every box score with that league's exact settings (TE premium, 6-point passing TDs, bonuses, and so on).

## Options

```text
python3 huddle.py --port 9000        use a different port
python3 huddle.py --host 0.0.0.0     let other devices on your network connect (phones, league mates)
python3 huddle.py --every 1          auto-update every hour
python3 huddle.py --live-every 30    refresh live box scores every 30 seconds during games (0 turns it off)
python3 huddle.py --history 4        keep 4 past seasons of stats
python3 huddle.py --no-browser       don't open a browser tab
python3 huddle.py --background       run without a console window (logs to data/huddle.log)
python3 huddle.py update --full      re-download everything once and exit
```

To try Huddle Stats from this folder, add `--edition stats` (no hosted leagues or accounts; it uses port 8766). <!-- stats: -->

## Where things live

- `data/huddle.db`: the SQLite database. Open it with any SQLite tool, or use the SQL Console. Delete it to start fresh.
- `data/huddle.log`: what Huddle did while running in the background, useful if something goes wrong.
- `Start Huddle.bat` and `start-mac-linux.sh`: the launchers.
- `core/`: the Python backend (`updater.py` syncs data, `queries.py` powers each page, `server.py` serves the app, `hosted.py` runs Huddle Leagues, `accounts.py` handles sign-in). <!-- stats: - `core/`: the Python backend (`updater.py` syncs data, `queries.py` powers each page, `server.py` serves the app). -->
- `tools/build.py`: makes the two downloads, `dist/Huddle-Stats.zip` and `dist/Huddle-Leagues.zip`. <!-- stats: -->
- `web/`: the browser app (plain HTML, CSS and JavaScript, no build step).

## Data sources

- **Sleeper**: players, injuries, weekly box scores, fantasy points, projections, trending players, and your leagues.
- **FantasyCalc**: dynasty and redraft trade values.
- **Open-Meteo**: free hourly weather forecasts at each outdoor stadium for kickoff.
- **nflverse** (open NFL data, CC BY 4.0): play-by-play with the nflfastR expected-points model, Pro-Football-Reference advanced stats and NFL Next Gen Stats. RBSDM.com and NFL Savant are built on this same play-by-play, so EPA and success rates line up with those sites. Pro-Football-Reference blocks automated downloads, so Huddle uses nflverse's weekly copy of PFR's advanced stats instead of PFR directly. SumerSports' terms don't allow automated access, so Huddle computes its own team tiers from the same play-by-play instead.

Huddle only reads public data and never posts anything to your Sleeper leagues. Huddle Leagues, accounts and passwords (stored salted and hashed) stay in `data/huddle.db` on your computer. <!-- stats: Huddle only reads public data and never posts anything to your Sleeper leagues. Everything it stores stays in `data/huddle.db` on your computer. -->
