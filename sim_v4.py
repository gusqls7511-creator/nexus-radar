import numpy as np

def run_monte_carlo(name, n_sims=1000, n_trades=100, init_seed=10_000_000,
                    win_rate=0.48, bet_ratio=0.10,
                    avg_win_dist=(0.35, 0.85, 2.20), win_probs=(0.65, 0.25, 0.10),
                    avg_loss_dist=(-0.03, -0.08, -0.40), loss_probs=(0.45, 0.545, 0.005)):
    final_equities = []
    max_drawdowns = []
    ruin_count = 0

    for _ in range(n_sims):
        equity = init_seed
        peak = init_seed
        mdd = 0.0

        for _ in range(n_trades):
            bet = equity * bet_ratio
            if np.random.rand() < win_rate:
                # 익절 구간: 기본(+35%), 중박(+85%), 홈런(+220%)
                r = np.random.choice(avg_win_dist, p=win_probs)
            else:
                # 손절 구간: 시간손절(-3%), 구조손절(-8%), 오퍼링폭락(-40%)
                r = np.random.choice(avg_loss_dist, p=loss_probs)

            equity += bet * r
            if equity <= init_seed * 0.2:
                ruin_count += 1
                equity = max(equity, 0)
                break
            if equity > peak:
                peak = equity
            dd = (equity - peak) / peak
            if dd < mdd:
                mdd = dd

        final_equities.append(equity)
        max_drawdowns.append(mdd * 100)

    med_eq = np.median(final_equities)
    med_ret = ((med_eq - init_seed) / init_seed) * 100
    avg_mdd = np.mean(max_drawdowns)
    top10 = ((np.percentile(final_equities, 90) - init_seed) / init_seed) * 100
    bot10 = ((np.percentile(final_equities, 10) - init_seed) / init_seed) * 100

    print(f"\n[{name}] (1,000회 시뮬레이션 / 회당 100매매)")
    print(f"  - 승률 설정      : {win_rate*100:.1f}%")
    print(f"  - 중간 최종자산  : {med_eq:,.0f}원 (수익률 {med_ret:+.1f}%)")
    print(f"  - 상위 10% 운    : {top10:+.1f}% | 하위 10% 운: {bot10:+.1f}%")
    print(f"  - 평균 MDD       : {avg_mdd:.1f}% | 계좌 파산(-80%) 확률: {ruin_count/n_sims*100:.1f}%")

if __name__ == "__main__":
    np.random.seed(42)
    # A. 기존 추격 매매 (낮은 승률, 오퍼링 피격 8%)
    run_monte_carlo("A. 기존 추격 매매", win_rate=0.22,
                    avg_loss_dist=(-0.10, -0.18, -0.40), loss_probs=(0.40, 0.50, 0.10))

    # B. v3.0 (단일 진입 + 사후 알람)
    run_monte_carlo("B. NEXUS v3.0", win_rate=0.34,
                    avg_loss_dist=(-0.06, -0.10, -0.40), loss_probs=(0.30, 0.685, 0.015))

    # C. v4.0 (ORB 분할 + 짝짓기 + 현금필터 + 30분 시간손절)
    run_monte_carlo("C. NEXUS v4.0 (고도화)", win_rate=0.48,
                    avg_loss_dist=(-0.03, -0.08, -0.40), loss_probs=(0.50, 0.497, 0.003))