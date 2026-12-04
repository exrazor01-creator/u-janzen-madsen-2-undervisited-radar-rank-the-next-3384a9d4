#!/usr/bin/env python3
"""Undervisited Radar: rank the Roblox games most likely to pass 100k visits
in the 30 days after the snapshot.

Method (fitted on the 12 public practice snapshots):
- Each eligible game gets a breakout probability P from an empirical survival
  table: P(future avg daily visits / last-3-day avg >= need/last3), where the
  table is keyed by (log-linear growth slope, R^2 of the log-linear fit) of
  the 14 daily counts. Steady growers (slope >= 0.05, R^2 >= 0.8) sustain
  their rate; noisy growers (R^2 < 0.3) collapse even with a steep slope.
- Brand-new games (fewer than 3 nonzero days) get a probability from their
  launch-day level, scaled by the week regime.
- The week regime (viral / normal / none-like) is read from platform
  momentum: total daily visits of all games, last 7 days vs first 7 days,
  and the same for established (>=25k) games. In a none-like week the
  growth table is scaled down hard, which drives the empty-list decision.
- Picks are added in P order while the marginal expected score rises, and
  the list is left empty when "no breakout at all" is the likelier outcome.
Pure stdlib, deterministic, no network, no randomness.
"""
import json
import math
import os
import sys

# ---------------------------------------------------------------------------
# Empirical survival table, fitted on the 12 practice snapshots (pooled).
# SURV[(slope_bin, r2_bin)] = P(fut_avg / last3 >= t) at TH grid points.
# slope bins: 0:<-0.05  1:[-0.05,0)  2:[0,0.05)  3:[0.05,0.10)  4:[0.10,0.15)
#             5:[0.15,0.20)  6:>=0.20
# r2 bins:    0:<0.3  1:[0.3,0.6)  2:[0.6,0.8)  3:[0.8,0.95)  4:>=0.95
# Small cells are shrunk toward their slope-bin marginal.
TH = [0.25, 0.5, 1, 1.5, 2, 3, 4, 5, 7, 10, 15, 20, 30, 50, 80]
SURV = {
    (0, 0): [0.955, 0.557, 0.135, 0.066, 0.064, 0.032, 0.031, 0.031, 0.029, 0.029, 0.029, 0.0, 0.0, 0.0, 0.0],
    (0, 1): [0.988, 0.454, 0.13, 0.082, 0.062, 0.022, 0.021, 0.021, 0.001, 0.001, 0.001, 0.0, 0.0, 0.0, 0.0],
    (0, 2): [0.995, 0.479, 0.033, 0.003, 0.003, 0.001, 0.001, 0.001, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
    (0, 3): [0.971, 0.361, 0.012, 0.002, 0.001, 0.001, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
    (0, 4): [0.896, 0.26, 0.053, 0.025, 0.024, 0.021, 0.002, 0.002, 0.001, 0.001, 0.001, 0.0, 0.0, 0.0, 0.0],
    (1, 0): [0.995, 0.916, 0.402, 0.139, 0.064, 0.029, 0.02, 0.015, 0.012, 0.01, 0.005, 0.005, 0.005, 0.005, 0.0],
    (1, 1): [0.999, 0.923, 0.239, 0.045, 0.022, 0.003, 0.002, 0.002, 0.001, 0.001, 0.001, 0.001, 0.001, 0.001, 0.0],
    (1, 2): [0.999, 0.907, 0.22, 0.065, 0.02, 0.009, 0.006, 0.004, 0.004, 0.003, 0.001, 0.001, 0.001, 0.001, 0.0],
    (1, 3): [0.996, 0.917, 0.351, 0.112, 0.051, 0.022, 0.014, 0.011, 0.009, 0.007, 0.004, 0.004, 0.004, 0.004, 0.0],
    (1, 4): [0.996, 0.917, 0.351, 0.112, 0.051, 0.022, 0.014, 0.011, 0.009, 0.007, 0.004, 0.004, 0.004, 0.004, 0.0],
    (2, 0): [0.994, 0.933, 0.495, 0.219, 0.123, 0.061, 0.043, 0.04, 0.03, 0.018, 0.015, 0.015, 0.012, 0.006, 0.0],
    (2, 1): [0.999, 0.985, 0.614, 0.273, 0.111, 0.044, 0.02, 0.019, 0.011, 0.002, 0.002, 0.002, 0.001, 0.001, 0.0],
    (2, 2): [0.997, 0.927, 0.644, 0.266, 0.117, 0.038, 0.024, 0.023, 0.017, 0.009, 0.008, 0.008, 0.006, 0.003, 0.0],
    (2, 3): [0.996, 0.945, 0.534, 0.236, 0.119, 0.055, 0.035, 0.033, 0.024, 0.013, 0.011, 0.011, 0.009, 0.004, 0.0],
    (2, 4): [0.996, 0.9, 0.509, 0.225, 0.114, 0.053, 0.034, 0.032, 0.023, 0.013, 0.011, 0.011, 0.008, 0.004, 0.0],
    (3, 0): [0.824, 0.558, 0.266, 0.162, 0.108, 0.035, 0.009, 0.006, 0.001, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
    (3, 1): [0.955, 0.913, 0.704, 0.344, 0.205, 0.108, 0.032, 0.027, 0.002, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
    (3, 2): [0.98, 0.937, 0.72, 0.458, 0.266, 0.117, 0.05, 0.02, 0.001, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
    (3, 3): [0.972, 0.911, 0.717, 0.568, 0.373, 0.183, 0.088, 0.064, 0.02, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
    (3, 4): [0.923, 0.806, 0.571, 0.362, 0.224, 0.102, 0.041, 0.026, 0.005, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
    (4, 0): [0.708, 0.461, 0.284, 0.214, 0.187, 0.118, 0.097, 0.066, 0.012, 0.002, 0.0, 0.0, 0.0, 0.0, 0.0],
    (4, 1): [0.639, 0.372, 0.236, 0.203, 0.177, 0.112, 0.075, 0.046, 0.028, 0.002, 0.0, 0.0, 0.0, 0.0, 0.0],
    (4, 2): [0.865, 0.715, 0.562, 0.488, 0.394, 0.285, 0.242, 0.139, 0.063, 0.004, 0.0, 0.0, 0.0, 0.0, 0.0],
    (4, 3): [0.962, 0.931, 0.899, 0.744, 0.605, 0.347, 0.253, 0.111, 0.049, 0.012, 0.0, 0.0, 0.0, 0.0, 0.0],
    (4, 4): [0.874, 0.734, 0.627, 0.489, 0.436, 0.3, 0.225, 0.095, 0.024, 0.004, 0.0, 0.0, 0.0, 0.0, 0.0],
    (5, 0): [0.772, 0.517, 0.467, 0.431, 0.345, 0.273, 0.223, 0.201, 0.122, 0.101, 0.043, 0.014, 0.014, 0.007, 0.007],
    (5, 1): [0.539, 0.272, 0.206, 0.177, 0.145, 0.118, 0.099, 0.091, 0.061, 0.053, 0.032, 0.005, 0.005, 0.003, 0.003],
    (5, 2): [0.796, 0.655, 0.555, 0.47, 0.376, 0.298, 0.243, 0.219, 0.133, 0.11, 0.047, 0.016, 0.016, 0.008, 0.008],
    (5, 3): [0.931, 0.868, 0.819, 0.759, 0.589, 0.47, 0.375, 0.336, 0.184, 0.145, 0.077, 0.021, 0.021, 0.018, 0.018],
    (5, 4): [0.891, 0.815, 0.761, 0.74, 0.616, 0.477, 0.399, 0.362, 0.242, 0.205, 0.05, 0.033, 0.033, 0.004, 0.004],
    (6, 0): [0.672, 0.587, 0.524, 0.444, 0.444, 0.36, 0.328, 0.275, 0.243, 0.138, 0.085, 0.042, 0.0, 0.0, 0.0],
    (6, 1): [0.416, 0.247, 0.172, 0.161, 0.161, 0.13, 0.119, 0.1, 0.088, 0.05, 0.031, 0.015, 0.0, 0.0, 0.0],
    (6, 2): [0.649, 0.591, 0.516, 0.495, 0.495, 0.373, 0.319, 0.283, 0.197, 0.093, 0.057, 0.029, 0.0, 0.0, 0.0],
    (6, 3): [0.77, 0.711, 0.6, 0.578, 0.578, 0.485, 0.463, 0.426, 0.37, 0.196, 0.126, 0.063, 0.0, 0.0, 0.0],
    (6, 4): [0.862, 0.827, 0.8, 0.747, 0.747, 0.611, 0.558, 0.436, 0.422, 0.258, 0.156, 0.078, 0.0, 0.0, 0.0],
}

# New-game (fewer than 3 nonzero days) breakout rate by launch-day level,
# pooled over practice; scaled by week regime at runtime.
NEW_BASE = [(100, 0.0), (200, 0.03), (400, 0.01), (800, 0.10),
            (1600, 0.21), (float("inf"), 0.05)]


def slope_bin(s):
    if s < -0.05:
        return 0
    if s < 0.0:
        return 1
    if s < 0.05:
        return 2
    if s < 0.10:
        return 3
    if s < 0.15:
        return 4
    if s < 0.20:
        return 5
    return 6


def r2_bin(r):
    if r < 0.3:
        return 0
    if r < 0.6:
        return 1
    if r < 0.8:
        return 2
    if r < 0.95:
        return 3
    return 4


def surv_at(vals, t):
    """Interpolate survival P(ratio >= t) in log-t over the TH grid."""
    if t <= 0:
        return 1.0
    if t <= TH[0]:
        # linear in t between P(0)=1 and P(TH[0])
        return 1.0 - (1.0 - vals[0]) * (t / TH[0])
    if t >= TH[-1]:
        return 0.0
    lt = math.log(t)
    for i in range(len(TH) - 1):
        if TH[i] <= t < TH[i + 1]:
            a, b = math.log(TH[i]), math.log(TH[i + 1])
            f = (lt - a) / (b - a) if b > a else 0.0
            return vals[i] + f * (vals[i + 1] - vals[i])
    return 0.0


def loglin(daily):
    """Log-linear slope and R^2 over nonzero days; (0, 0) if too few."""
    xs, ys = [], []
    for i, v in enumerate(daily):
        try:
            v = float(v)
        except (TypeError, ValueError):
            continue
        if v > 0:
            xs.append(float(i))
            ys.append(math.log(v))
    n = len(xs)
    if n < 3:
        return 0.0, 0.0, n
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx <= 0:
        return 0.0, 0.0, n
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    slope = sxy / sxx
    ss_tot = sum((y - my) ** 2 for y in ys)
    if ss_tot <= 0:
        return slope, 1.0, n
    ss_res = sum((y - (my + slope * (x - mx))) ** 2 for x, y in zip(xs, ys))
    r2 = 1.0 - ss_res / ss_tot
    if r2 < 0.0:
        r2 = 0.0
    elif r2 > 1.0:
        r2 = 1.0
    return slope, r2, n


def regime(games):
    """Week regime from two snapshot observables.

    - n_steady: games growing steadily (log-linear slope >= 0.05 and
      R^2 >= 0.8). Practice ranges are cleanly separated: none weeks 2-4,
      quiet 7-15, normal 21-26, viral 34-46.
    - plat / est momentum: last-7 vs first-7 total daily visits, all games
      and established (>=25k) games. None weeks: plat <= 1.06, est <= 0.96.
    Returns (mult, kind). mult scales the growth table (fitted medians of
    future/last3 for steady growers: none 0.75, quiet 2.56, normal 2.50,
    viral 4.36, pooled ~3.0, hence 0.3 / 0.8 / 0.85 / 1.35).
    """
    def mom(gs):
        f7 = 0.0
        l7 = 0.0
        for g in gs:
            d = g.get("daily_visits") or []
            if len(d) >= 14:
                f7 += sum(d[:7])
                l7 += sum(d[-7:])
            elif d:
                half = len(d) // 2
                f7 += sum(d[:half]) if half else 0.0
                l7 += sum(d[half:]) if half else sum(d)
        return (l7 / f7) if f7 > 0 else 1.0
    plat = mom(games)
    est = mom([g for g in games
               if isinstance(g.get("visits"), (int, float)) and g["visits"] >= 25000])
    n_steady = 0
    for g in games:
        try:
            if g["visits"] >= 25000:
                continue
        except (KeyError, TypeError):
            continue
        slope, r2, _nz = loglin(g.get("daily_visits") or [])
        if slope >= 0.05 and r2 >= 0.8:
            n_steady += 1
    # Tiny snapshots (the brief's example has 2 games) carry no regime
    # signal in counts; fall back to momentum only.
    if len(games) < 50:
        if plat <= 1.07 and est <= 0.98:
            return 0.30, "none"
        if plat >= 1.28:
            return 1.35, "viral"
        return 1.0, "mid"
    if n_steady <= 4 or (plat <= 1.07 and est <= 0.98):
        return 0.30, "none"
    if n_steady >= 31:
        return 1.35, "viral"
    if n_steady >= 18:
        return 0.85, "mid"
    return 0.80, "mid"


def new_game_p(level, favr, sess, kind):
    p = 0.0
    for cap, v in NEW_BASE:
        if level < cap:
            p = v
            break
    mult = {"viral": 2.5, "mid": 0.8, "none": 0.05}[kind]
    p *= mult
    if sess >= 20:
        p *= 1.3
    if favr >= 0.05:
        p *= 1.2
    return min(p, 0.5)


# Recalibration of the raw table probability, from the pooled practice
# calibration curve (raw P bucket -> realised breakout rate): the raw
# probabilities are about right above 0.3 but run ~2x hot in the 0.05-0.25
# band, which otherwise inflates the expected-breakout count and makes the
# list too long on quiet weeks. Monotone, so it never changes the ranking.
CAL = [(0.0, 0.005), (0.05, 0.03), (0.1, 0.06), (0.15, 0.08), (0.2, 0.11),
       (0.25, 0.20), (0.3, 0.30), (0.4, 0.45), (0.5, 0.50), (0.6, 0.55),
       (0.7, 0.75), (0.8, 0.80), (0.9, 0.90), (1.0, 0.90)]


def calibrate(p):
    if p <= 0.0:
        return CAL[0][1]
    for i in range(len(CAL) - 1):
        x0, y0 = CAL[i]
        x1, y1 = CAL[i + 1]
        if x0 <= p <= x1:
            f = (p - x0) / (x1 - x0) if x1 > x0 else 0.0
            return y0 + f * (y1 - y0)
    return CAL[-1][1]


def rank_games(games):
    """Return list of (id, P) sorted best-first, and expected #breakouts."""
    mult, kind = regime(games)
    scored = []
    for g in games:
        try:
            visits = g["visits"]
            if not isinstance(visits, (int, float)) or visits < 0 or visits >= 25000:
                continue
            gid = g["id"]
            if not isinstance(gid, str):
                continue
        except (KeyError, TypeError):
            continue
        daily = g.get("daily_visits") or []
        daily = [v if isinstance(v, (int, float)) and v >= 0 else 0 for v in daily]
        fav = g.get("favorites") or 0
        if not isinstance(fav, (int, float)) or fav < 0:
            fav = 0
        sess = g.get("avg_session_min") or 0
        if not isinstance(sess, (int, float)) or sess < 0:
            sess = 0
        favr = fav / visits if visits > 0 else 0.0
        need = (100000.0 - visits) / 30.0
        last3 = (sum(daily[-3:]) / 3.0) if daily else 0.0
        slope, r2, nz = loglin(daily)
        if nz < 3:
            level = max(daily) if daily else 0.0
            p = new_game_p(level, favr, sess, kind)
            proj = visits + 30.0 * level
        else:
            base = last3 * mult
            if base <= 0:
                p = 0.0
            else:
                t = need / base
                p = surv_at(SURV[(slope_bin(slope), r2_bin(r2))], t)
            # Recent acceleration: last-3-day mean vs median of last 7 days.
            # For steady growers this separates cleanly (practice, last3>=300,
            # r2>=0.8: BO rate 0.00 at a<1.0, 0.23 at 1.0-1.5, 0.62 at 1.5-2.0,
            # 0.15 at a>=3 where a spike inflates the last days). A game whose
            # recent level fell below its own week's median is fading.
            if nz >= 3 and daily:
                tail = sorted(daily[-7:])
                m = len(tail)
                med7 = tail[m // 2] if m % 2 else 0.5 * (tail[m // 2 - 1] + tail[m // 2])
                if med7 > 0:
                    a = last3 / med7
                    if a < 1.0:
                        p *= 0.4
                    elif a < 1.5:
                        pass
                    elif a < 2.5:
                        p *= 1.35
                    else:
                        p *= 0.6
            # Short histories (3-4 nonzero days) have a shaky R^2: blend
            # toward the new-game estimate.
            if nz <= 4:
                level = max(daily) if daily else 0.0
                pn = new_game_p(level, favr, sess, kind)
                p = 0.5 * p + 0.5 * pn
            proj = visits + 30.0 * base
        # Mild quality tilt: favorites share and session length correlate
        # weakly with staying power; keep it small so it never overrides
        # the growth table.
        if favr >= 0.08:
            p *= 1.05
        elif favr < 0.02:
            p *= 0.95
        if sess >= 25:
            p *= 1.03
        p = calibrate(p)
        scored.append((gid, min(max(p, 0.0), 0.99), proj))
    scored.sort(key=lambda x: (-x[1], -x[2], x[0]))
    exp_bo = sum(p for _, p, _ in scored)
    return scored, exp_bo


def choose(scored, exp_bo):
    """Pick the prefix (<=10) maximising expected score, or [] when the
    likeliest outcome is no breakout at all."""
    if not scored or scored[0][1] < 0.05:
        return []
    w = [1.0 / math.log2(i + 1) for i in range(1, 11)]
    # P(no breakout) under a Poisson(exp_bo) model; empty list scores 1
    # exactly in that event and 0 otherwise.
    p_empty = math.exp(-exp_bo)
    best_n = 0
    best_e = p_empty
    s = 0.0
    for n in range(1, min(10, len(scored)) + 1):
        s += scored[n - 1][1] * w[n - 1]
        den_n = max(n, exp_bo)
        den = 0.0
        # sum of w over ranks 1..ceil(den_n), fractional last term
        full = int(den_n)
        for i in range(full):
            den += w[i] if i < len(w) else 1.0 / math.log2(i + 2)
        frac = den_n - full
        if frac > 0:
            idx = full  # 0-based rank full+1
            den += frac * (w[idx] if idx < len(w) else 1.0 / math.log2(idx + 2))
        e = s / den if den > 0 else 0.0
        if e > best_e:
            best_e = e
            best_n = n
    return [gid for gid, _, _ in scored[:best_n]]


def solve(snapshot):
    try:
        games = snapshot.get("games") or []
    except AttributeError:
        return []
    if not isinstance(games, list):
        return []
    scored, exp_bo = rank_games(games)
    return choose(scored, exp_bo)


def read_snapshot():
    """Input modes: argv files, $MAKEFUN_INPUT_DIR/*.in, else stdin."""
    if len(sys.argv) >= 3:
        with open(sys.argv[1], "r", encoding="utf-8", errors="replace") as f:
            return json.load(f), sys.argv[2]
    if len(sys.argv) == 2:
        with open(sys.argv[1], "r", encoding="utf-8", errors="replace") as f:
            return json.load(f), None
    in_dir = os.environ.get("MAKEFUN_INPUT_DIR", "/input")
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    try:
        names = sorted(n for n in os.listdir(in_dir) if n.endswith(".in"))
    except OSError:
        names = []
    if names:
        name = names[0]
        with open(os.path.join(in_dir, name), "r", encoding="utf-8",
                  errors="replace") as f:
            data = json.load(f)
        return data, os.path.join(out_dir, name[:-3] + ".out")
    # Fall back to stdin (closed on the grader -> empty -> empty answer).
    raw = sys.stdin.read()
    if not raw.strip():
        return {"games": []}, None
    return json.loads(raw), None


def write_answer(path, ranked):
    text = json.dumps({"ranked": ranked})
    if path:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        sys.stdout.write(text)


def main():
    out_path = None
    try:
        snapshot, out_path = read_snapshot()
    except Exception:
        snapshot, out_path = {"games": []}, None
        # If argv gave an output path, still honour it.
        if len(sys.argv) >= 3:
            out_path = sys.argv[2]
    try:
        ranked = solve(snapshot if isinstance(snapshot, dict) else {})
    except Exception:
        ranked = []
    try:
        write_answer(out_path, ranked)
    except Exception:
        # Last resort: try stdout so the run still ends cleanly.
        try:
            sys.stdout.write(json.dumps({"ranked": []}))
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
