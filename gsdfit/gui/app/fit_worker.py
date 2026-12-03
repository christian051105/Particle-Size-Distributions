"""
gui/fit_worker.py
==================
Runs curve_fit in a background QThread so clicking doesn't freeze the
UI while scipy works.
"""

import numpy as np
from scipy.optimize import curve_fit, OptimizeWarning
import warnings
from PyQt6.QtCore import QThread, pyqtSignal

from gsdfit.gui.models import (
    gaussian, bi_gaussian, bi_weibull, weibull_component,
    bi_power_law, log_bi_power_law,
    bi_rr_density, rr_density_phi,
    bimodality_B, bi_rr_cdf, entropy_of_info,
)

#----------------------------------------------------------------------
#Goodness of fit calculations
#----------------------------------------------------------------------
def calc_rmse(model,params,x,y):
    y_fit = model(x, *params)
    rmse = float(np.sqrt(np.mean((y - y_fit) ** 2)))
    return rmse

def calc_r2(model,params,x,y):
    y_fit = model(x, *params)
    ss_tot = np.sum((y - y.mean()) ** 2)
    if ss_tot == 0:
        return np.nan
    r2 = float(1 - np.sum((y - y_fit) ** 2) / ss_tot)
    return r2

def calc_BI(mu1,mu2,sig1,sig2,p):
    BI = (np.sqrt(2) * abs(mu2 - mu1) / np.sqrt(sig1 ** 2 + sig2 ** 2)
              * np.sqrt(p * (1.0 - p)))
    return BI

def order_size(lam1,sig1,lam2,sig2,w=None,phi=False):
    "Lam1 and lam2 are assumed to be in millimetres unless phi is specified and reorder lam1 as the coarse population (smaller phi, larger millimetres)."
    if phi:
        if lam1 > lam2:
                if w is not None:
                    w = 1 - w
                lam1, lam2 = lam2, lam1
                sig1, sig2 = sig2, sig1
    else:
        if lam1 < lam2:
                if w is not None:
                    w = 1 - w
                lam1, lam2 = lam2, lam1
                sig1, sig2 = sig2, sig1
    return lam1, sig1, lam2, sig2, w


# ---------------------------------------------------------------------
# Multistart fitting for the density models
# ---------------------------------------------------------------------
def _multistart_fit(model, x, y, p0, lb, ub, loc_idx, loc_is_phi,
                    n_trials=20, maxfev=50000):
    """
    Fit from the click-based guess and perturbed copies of it, and keep
    the solution with the lowest sum of squared residuals.

    loc_idx    : positions of the two location parameters in p0. Each
                 must be followed directly by its shape parameter.
    loc_is_phi : True if the locations are in phi, False if in mm.

    Returns popt and pcov with the coarse population first.
    """
    rng = np.random.default_rng(0)
    p0 = np.asarray(p0, dtype=float)
    best = None
    for trial in range(n_trials):
        start = p0.copy()
        if trial > 0:
            start *= rng.uniform(0.5, 1.8, size=len(p0))
            for i in loc_idx:
                s = rng.uniform(-1.0, 1.0)  # shift in phi units
                start[i] = p0[i] + s if loc_is_phi else p0[i] * 2.0 ** s
        start = np.clip(start, lb, ub)
        try:
            popt, pcov = curve_fit(model, x, y, p0=start,
                                   bounds=(lb, ub), maxfev=maxfev)
        except RuntimeError:
            continue
        ssr = float(np.sum((y - model(x, *popt)) ** 2))
        if np.isfinite(ssr) and (best is None or ssr < best[0]):
            best = (ssr, popt, pcov)
    if best is None:
        raise RuntimeError("All multistart attempts failed to converge.")
    _, popt, pcov = best

    # Put the coarse population first (smaller phi or larger mm).
    i, j = loc_idx
    if (popt[i] > popt[j]) if loc_is_phi else (popt[i] < popt[j]):
        w = ({0, 1, 2, 3, 4} - {i, i + 1, j, j + 1}).pop()  # weight index
        order = list(range(5))
        order[i], order[i + 1], order[j], order[j + 1] = j, j + 1, i, i + 1
        popt, pcov = popt[order], pcov[np.ix_(order, order)]
        popt[w] = 1.0 - popt[w]
    return popt, pcov


# ---------------------------------------------------------------------
# Bi-Gaussian
# ---------------------------------------------------------------------
def _fit_bi_gaussian(arrays, clicks):
    unit = "wt.%"

    phi_labels = arrays["phi"]  # Phi bin centres.

    mass_pct = arrays["weight_pct"]  # Mass percent in bin.

    mass_frac = mass_pct / mass_pct.sum()  # Mass fraction per bin.

    phi_bin_width = arrays["phi_bin_width"]  # Bin width in phi.

    # Seed initial guesses from user input.
    (phi1, y1), (phi2, y2) = sorted(clicks, key=lambda pt: pt[0])
    mu1_guess, mu2_guess = phi1, phi2  # Initial mean peak positions from user input.

    default_sigma = 1.0
    y1_frac = max(y1 / mass_pct.sum() if mass_pct.sum() > 0 else 0, 1e-6)  # Mass fraction at selected points.
    y2_frac = max(y2 / mass_pct.sum() if mass_pct.sum() > 0 else 0, 1e-6)

    w_guess = y1 / (y1 + y2) if (y1 + y2) > 0 else 0.5

    sigma1_guess = max(w_guess / (y1_frac * np.sqrt(2 * np.pi)), 0.3) if y1_frac > 0 else default_sigma
    sigma2_guess = max((1 - w_guess) / (y2_frac * np.sqrt(2 * np.pi)), 0.3) if y2_frac > 0 else default_sigma
    sigma1_guess = float(np.clip(sigma1_guess, 0.3, 6.0))
    sigma2_guess = float(np.clip(sigma2_guess, 0.3, 6.0))

    p0 = [mu1_guess, sigma1_guess, mu2_guess, sigma2_guess, w_guess]  # Initial parameter guess.

    phi_span = float(phi_labels.max() - phi_labels.min())

    # Set bounds for parameters.
    lb = [phi_labels.min() - phi_span, 0.05, phi_labels.min() - phi_span, 0.05, 0.01]
    ub = [phi_labels.max() + phi_span, phi_span, phi_labels.max() + phi_span, phi_span, 0.99]
    p0 = list(np.clip(p0, lb, ub))

    def bi_gaussian_binned(phi, mu1, sigma1, mu2, sigma2, p):
        return bi_gaussian(phi, mu1, sigma1, mu2, sigma2, p) * phi_bin_width  # Normalize the bi-Gaussian to one.

    #Fitting
    popt, pcov = _multistart_fit(
        bi_gaussian_binned, phi_labels, mass_frac,
        p0, lb, ub, loc_idx=[0, 2], loc_is_phi=True
    )
    perr = np.sqrt(np.diag(pcov))
    mu1, sig1, mu2, sig2, p = popt  # Already ordered, coarse population first.

    rmse = calc_rmse(bi_gaussian_binned,popt,phi_labels,mass_frac) * 100  # RMSE mass fraction in wt.%.
    r2 = calc_r2(bi_gaussian_binned,popt,phi_labels,mass_frac)

    BI = calc_BI(mu1,mu2,sig1,sig2,p)
    B = bimodality_B(mu1, mu2, sig1, sig2, p)
    H, H_norm = entropy_of_info(mass_frac, bin_width=phi_bin_width)

    phi_smooth = np.linspace(phi_labels.min() - 1.0, phi_labels.max() + 1.0, 1000)


    y_total = bi_gaussian(phi_smooth, *popt) * phi_bin_width * 100  # Density to mass fraction to wt.%.
    y_pop1 = p*gaussian(phi_smooth,mu1,sig1) * phi_bin_width * 100
    y_pop2 = (1 - p)*gaussian(phi_smooth,mu2,sig2) * phi_bin_width * 100

    summary = (
        f"BI-GAUSSIAN FIT (best of 20 multistart attempts)\n"
        f"  mu1    = {mu1:+.3f} phi  ± {perr[0]:.3f}\n"
        f"  sigma1 = {sig1:.3f} phi  ± {perr[1]:.3f}\n"
        f"  mu2    = {mu2:+.3f} phi  ± {perr[2]:.3f}\n"
        f"  sigma2 = {sig2:.3f} phi  ± {perr[3]:.3f}\n"
        f"  p      = {p:.4f}        ± {perr[4]:.4f}\n"
        f"  BI     = {BI:.3f}  ({'bimodal' if BI > 1.1 else 'unimodal'})\n"
        f"  B      = {B:.3f}\n"
        f"  RMSE   = {rmse:.4f} wt.%\n"
        f"  R²      = {r2:.4f}\n"
        f"  Unit    = {unit}"

    )

    return {
        "params": {"phi_bin_width":phi_bin_width,"rmse (wt.%)":rmse,"R^2":r2,"mu1": mu1, "sigma1": sig1, "mu2": mu2, "sigma2": sig2,
                    "p": p, "BI": BI, "B": B, "entropy_bits":H, "entropy_norm":H_norm,
                    **dict(zip(["mu1_se", "sigma1_se", "mu2_se", "sigma2_se", "p_se"], perr))},
        "phi_smooth": phi_smooth,
        "y_total": y_total,
        "y_pop1": y_pop1,
        "y_pop2": y_pop2,
        "total_label": "Bi-Gaussian fit",
        "pop1_label": f"Coarse population: $\\mu_1$ = {mu1:.2f} $\\phi$, $\\sigma_1$ = {sig1:.3f}",
        "pop2_label": f"Fine population: $\\mu_2$ = {mu2:.2f} $\\phi$, $\\sigma_2$ = {sig2:.3f}",
        "summary_text": summary,
    }


# ---------------------------------------------------------------------
# Bi-Weibull
# ---------------------------------------------------------------------
def _fit_bi_weibull(arrays, clicks):
    unit = "wt.%"
    phi_labels = arrays["phi"]
    mass_pct = arrays["weight_pct"]
    mass_frac = mass_pct / mass_pct.sum()
    phi_bin_width = arrays["phi_bin_width"]

    (phi1, y1), (phi2, y2) = sorted(clicks, key=lambda pt: pt[0])

    lam1_guess = 2.0 ** (-phi1)
    lam2_guess = 2.0 ** (-phi2)
    n1_guess = 1.0
    n2_guess = 1.0
    q_guess = y1 / (y1 + y2) if (y1 + y2) > 0 else 0.5

    p0 = [lam1_guess, n1_guess, lam2_guess, n2_guess, q_guess]
    lb = [1e-4, 0.05, 1e-7, 0.05, 0.01]
    ub = [500., 5.0, 10., 5.0, 0.99]
    p0 = list(np.clip(p0, lb, ub))

    def bi_weibull_binned(phi, lam1, n1, lam2, n2, q):
        return bi_weibull(phi, lam1, n1, lam2, n2, q) * phi_bin_width

    popt, pcov = _multistart_fit(
        bi_weibull_binned, phi_labels, mass_frac,
        p0, lb, ub, loc_idx=[0, 2], loc_is_phi=False
    )
    perr = np.sqrt(np.diag(pcov))

    lam1, n1, lam2, n2, q = popt  # Already ordered, coarse population first.


    rmse = calc_rmse(bi_weibull_binned,popt,phi_labels,mass_frac)*100  # RMSE for mass per bin in wt.%.
    r2   = calc_r2(bi_weibull_binned,popt,phi_labels,mass_frac)

    lam1_phi = -np.log2(lam1)
    lam2_phi = -np.log2(lam2)

    phi_smooth = np.linspace(phi_labels.min() - 1.0, phi_labels.max() + 1.0, 1000)
    y_total = bi_weibull(phi_smooth, *popt) * phi_bin_width * 100
    y_pop1 = q * weibull_component(phi_smooth, lam1, n1) * phi_bin_width * 100
    y_pop2 = (1 - q) * weibull_component(phi_smooth, lam2, n2) * phi_bin_width * 100

    summary = (
        f"BI-LENGTH BIASED WEIBULL FIT (best of 20 multistart attempts)\n"
        f"  lambda1 = {lam1:.4f} mm ({lam1_phi:+.3f} phi)  ± {perr[0]:.4f}\n"
        f"  n1      = {n1:.4f}  ± {perr[1]:.4f}\n"
        f"  lambda2 = {lam2:.6f} mm ({lam2_phi:+.3f} phi)  ± {perr[2]:.6f}\n"
        f"  n2      = {n2:.4f}  ± {perr[3]:.4f}\n"
        f"  q       = {q:.4f}  ± {perr[4]:.4f}\n"
        f"  RMSE    = {rmse:.4f} wt.%\n"
        f"  R²      = {r2:.4f}\n"
        f"  Unit    = {unit}"

    )

    return {
        "params": {"phi_bin_width":phi_bin_width,"rmse (wt.%)":rmse,"R^2":r2,"lam1":lam1_phi,"lambda1_mm": lam1, "n1": n1,"lam2":lam2_phi, "lambda2_mm": lam2,
                    "n2": n2, "q": q,
                    **dict(zip(["lambda1_mm_se", "n1_se", "lambda2_mm_se", "n2_se", "q_se"], perr))},
        "phi_smooth": phi_smooth,
        "y_total": y_total,
        "y_pop1": y_pop1,
        "y_pop2": y_pop2,
        "total_label": "Bi-Length Biased Weibull fit",
        "pop1_label": f"Coarse population: $\\lambda_1$ = {lam1:.3f} mm, $n_1$ = {n1:.3f}",
        "pop2_label": f"Fine population: $\\lambda_2$ = {lam2:.5f} mm, $n_2$ = {n2:.3f}",
        "summary_text": summary,
    }


# ---------------------------------------------------------------------
# Bi-Rosin-Rammler — PDF (density fit only; no cumulative here)
# ---------------------------------------------------------------------
def _fit_bi_rr(arrays, clicks):
    print("Running the bi-Rosin-Rammler PDF fit.")
    unit = "wt.%"
    phi_data = arrays["phi"]
    wt_pct_norm = arrays["weight_pct"]  # Normalize to 100%.
    mass_frac = wt_pct_norm/wt_pct_norm.sum()

    print(f"RR integral: {wt_pct_norm.sum()}")
    phi_bin_width = arrays["phi_bin_width"]

    # rr_clicker.py expects (coarse_click, fine_click) in order, unsorted —
    # coarse first, fine second. Our clicks come in whatever order the user
    # clicked, so sort by phi (fine phi is numerically larger) to guarantee
    # coarse-then-fine regardless of click order.

    (phi_coarse, y_coarse), (phi_fine, y_fine) = sorted(clicks, key=lambda pt: pt[0])

    sigma1_guess = 2.0 ** (-phi_coarse)
    sigma2_guess = 2.0 ** (-phi_fine)
    w_guess = y_coarse / (y_coarse + y_fine) if (y_coarse + y_fine) > 0 else 0.5

    p0 = [w_guess, sigma1_guess, 4.0, sigma2_guess, 4.0]
    lower = [0.0, 1e-4, 0.3, 1e-4, 0.3]
    upper = [1.0, 50.0, 15.0, 50.0, 15.0]
    p0 = list(np.clip(p0, lower, upper))

    def bi_rr_density_binned(phi, w, sigma1, k1, sigma2, k2):
        return bi_rr_density(phi, w, sigma1, k1, sigma2, k2)*phi_bin_width

    popt, pcov = _multistart_fit(
        bi_rr_density_binned, phi_data, mass_frac,
        p0, lower, upper, loc_idx=[1, 3], loc_is_phi=False
    )
    w_fit, lambda1_fit, n1_fit, lambda2_fit, n2_fit = popt  # Already ordered, coarse population first.


    r2=calc_r2(bi_rr_density_binned,popt,phi_data,mass_frac)
    rmse=calc_rmse(bi_rr_density_binned,popt,phi_data,mass_frac)*100

    perr = np.sqrt(np.diag(pcov))
    w_err, s1_err, k1_err, s2_err, k2_err = perr

    lam1_phi = -np.log2(lambda1_fit)
    lam2_phi = -np.log2(lambda2_fit)

    phi_smooth = np.linspace(phi_data.min() - 0.5, phi_data.max() + 0.5, 1000)
    y_total = bi_rr_density(phi_smooth, w_fit, lambda1_fit, n1_fit, lambda2_fit, n2_fit)*phi_bin_width*100
    y_pop1 =  w_fit * rr_density_phi(phi_smooth, lambda1_fit, n1_fit)*phi_bin_width*100
    y_pop2 =  (1 - w_fit) * rr_density_phi(phi_smooth, lambda2_fit, n2_fit)*phi_bin_width*100

    summary = (
        f"BI-ROSIN-RAMMLER FIT (PDF, best of 20 multistart attempts)\n"
        f"  w (coarse mass fraction) = {w_fit:.4f} ± {w_err:.4f}\n"
        f"  lambda_coarse = {lambda1_fit:.5f} mm (phi={lam1_phi:.3f})  ± {s1_err:.5f}\n"
        f"  k_coarse      = {n1_fit:.4f}  ± {k1_err:.4f}\n"
        f"  lambda_fine   = {lambda2_fit:.5f} mm (phi={lam2_phi:.3f})  ± {s2_err:.5f}\n"
        f"  k_fine        = {n2_fit:.4f}  ± {k2_err:.4f}\n"
        f"  RMSE    = {rmse:.4f} wt.%\n"
        f"  R²      = {r2:.4f}\n"
        f"  Unit    = {unit}"

    )

    return {
        "params": {"phi_bin_width":phi_bin_width,"rmse (wt.%)":rmse,"R^2":r2,"w": w_fit, "sigma_coarse (phi)":lam1_phi,"sigma_coarse_mm": lambda1_fit, "k_coarse": n1_fit,
                    "sigma_fine (phi)":lam2_phi,"sigma_fine_mm": lambda2_fit, "k_fine": n2_fit,
                    "w_se": w_err, "sigma_coarse_mm_se": s1_err, "k_coarse_se": k1_err,
                    "sigma_fine_mm_se": s2_err, "k_fine_se": k2_err},
        "phi_smooth": phi_smooth,
        "y_total": y_total,
        "y_pop1": y_pop1,
        "y_pop2": y_pop2,
        "total_label": f"Bi-Rosin-Rammler fit (R²={r2:.3f})",
        "pop1_label": f"Coarse population: $d'_c$ = {lambda1_fit:.3f} mm, $k_c$ = {n1_fit:.3f}",
        "pop2_label": f"Fine population: $d'_f$ = {lambda2_fit:.3f} mm, $k_f$ = {n2_fit:.3f}",
        "summary_text": summary,
    }




def _fit_bi_rr_cdf(arrays, clicks=None):
    """
    Independently fits the bi-Rosin-Rammler cumulative curve M(>l)/M_T
    directly against the empirical cumulative data. Fully automatic —
    no clicks needed. `clicks` is accepted (and ignored) only to keep
    the same call signature as every other MODEL_FIT_FUNCS entry.
    """
    unit = "Cumulative mass fraction"
    phi_data = arrays["phi"]
    wt_pct_norm = arrays["weight_pct"]
    phi_bin_width=arrays["phi_bin_width"]

    # Empirical cumulative "coarser than" curve, M(>l)/M_T. Diameter
    # l = 2^-phi is a DECREASING function of phi, so the coarse end of
    # the sample sits at very NEGATIVE phi (huge l) and the fine end at
    # very POSITIVE phi (tiny l). Confirmed against a reference plot:
    # M(>l)/M_T -> 1 at the coarse (low-phi) end and -> 0 at the fine
    # (high-phi) end — i.e. the curve decreases as phi increases. This
    # is 1 minus the cumulative mass fraction from the fine end, i.e.
    # the cumulative mass fraction STRICTLY COARSER than the current
    # bin, shifted by one bin so a bin's own mass isn't counted as
    # "coarser than itself".
    order = np.argsort(phi_data)
    phi_data_sorted = phi_data[order]
    mass_frac_sorted = wt_pct_norm[order] / wt_pct_norm.sum()

    M_gt_l_data = 1.0 - np.cumsum(mass_frac_sorted)
    M_gt_l_data = np.concatenate(([1.0], M_gt_l_data[:-1]))
    diam_mm_data = 2.0 ** (-phi_data_sorted)

    phi_span = float(phi_data.max() - phi_data.min())

    def _phi_at_quantile(q):
        """phi where the empirical M(>l)/M_T curve crosses value q.
        The curve is DECREASING in phi, so reverse both arrays before
        np.interp, which requires increasing x."""
        m_rev = M_gt_l_data[::-1]
        phi_rev = phi_data_sorted[::-1]
        return float(np.interp(q, m_rev, phi_rev))

    # Since the curve FALLS with phi, the coarse component's
    # characteristic scale sits nearer the HIGH-quantile crossing
    # (large M, low/negative phi) and the fine component's nearer the
    # LOW-quantile crossing (small M, high/positive phi).
    phi_75 = _phi_at_quantile(0.75)
    phi_25 = _phi_at_quantile(0.25)

    # local steepness near each crossing, from the empirical curve's
    # own slope — steeper means a higher k. Guard against zero or negative
    # dphi from duplicate or unsorted points.
    def _local_slope(phi_at, window=None):
        window = window or max(phi_span * 0.05, 1e-6)
        mask = np.abs(phi_data_sorted - phi_at) <= window
        if mask.sum() < 2:
            return 1.0
        xs = phi_data_sorted[mask]
        ys = M_gt_l_data[mask]
        dphi = xs.max() - xs.min()
        if dphi <= 1e-9:
            return 1.0
        return float(abs((ys[np.argmax(xs)] - ys[np.argmin(xs)]) / dphi))

    slope_75 = _local_slope(phi_75)
    slope_25 = _local_slope(phi_25)
    k_guess_coarse = float(np.clip(1.0 + slope_75 * 2.0, 0.5, 10.0))
    k_guess_fine = float(np.clip(1.0 + slope_25 * 2.0, 0.5, 10.0))

    # coarse component (subscript 1) -> high-M/low-phi crossing;
    # fine component (subscript 2) -> low-M/high-phi crossing
    sigma1_guess = float(np.clip(2.0 ** (-phi_75), 1e-6, 1e6))
    sigma2_guess = float(np.clip(2.0 ** (-phi_25), 1e-6, 1e6))

    # w guess from the curve's flattest (lowest-slope) point between the
    # 0.75 and 0.25 crossings. The curve is "coarser than", so the
    # coarse population's mass fraction is 1 minus its value there.
    # Falls back to 0.5 if no clear interior plateau exists.
    interior = (phi_data_sorted > phi_75) & (phi_data_sorted < phi_25)
    if interior.sum() >= 3:
        interior_phi = phi_data_sorted[interior]
        interior_m = M_gt_l_data[interior]
        grad = np.abs(np.gradient(interior_m, interior_phi))
        w_guess = float(np.clip(1.0 - interior_m[np.argmin(grad)], 0.05, 0.95))
    else:
        w_guess = 0.5

    p0_base = [w_guess, sigma1_guess, k_guess_coarse, sigma2_guess, k_guess_fine]

    # Bounds scaled to the dataset's own phi range rather than a fixed
    # mm window — fixed bounds let sigma/k collapse onto an arbitrary
    # wall far from any physically sensible value for datasets whose
    # actual size range sits elsewhere.
    sigma_lo = float(np.clip(2.0 ** (-(phi_data.max() + phi_span)), 1e-6, 1e-3))
    sigma_hi = float(np.clip(2.0 ** (-(phi_data.min() - phi_span)), 1e3, 1e6))
    lower = [0.0, sigma_lo, 0.3, sigma_lo, 0.3]
    upper = [1.0, sigma_hi, 15.0, sigma_hi, 15.0]
    p0_base = list(np.clip(p0_base, lower, upper))

    rng = np.random.default_rng(0)
    n_trials = 20
    best_sse = np.inf
    best_popt = None
    best_pcov = None

    for trial in range(n_trials):
        if trial == 0:
            p0_trial = p0_base
        else:
            factors = rng.uniform(0.5, 1.8, size=5)
            p0_trial = list(np.clip(np.array(p0_base) * factors, lower, upper))

        try:
            popt_trial, pcov_trial = curve_fit(
                bi_rr_cdf, phi_data_sorted, M_gt_l_data,
                p0=p0_trial, bounds=(lower, upper), maxfev=50000
            )
        except RuntimeError:
            continue

        fit_vals_trial = bi_rr_cdf(phi_data_sorted, *popt_trial)
        if not np.all(np.isfinite(fit_vals_trial)):
            continue
        sse_res_trial = np.sum((M_gt_l_data - fit_vals_trial) ** 2)


        if sse_res_trial < best_sse:
            best_sse = sse_res_trial
            best_popt = popt_trial
            best_pcov = pcov_trial

    if best_popt is None:
        raise RuntimeError(
            "All multistart attempts failed to converge for the "
            "Bi-Rosin-Rammler Cumulative fit."
        )

    popt, pcov = best_popt, best_pcov
    w_fit, sigma1_fit, k1_fit, sigma2_fit, k2_fit = popt
    perr = np.sqrt(np.diag(pcov))
    w_err, s1_err, k1_err, s2_err, k2_err = perr
    if sigma1_fit < sigma2_fit: #errors must follow the population swap below
        s1_err, k1_err, s2_err, k2_err = s2_err, k2_err, s1_err, k1_err

    sigma1_fit, k1_fit, sigma2_fit, k2_fit, w_fit = order_size(sigma1_fit, k1_fit, sigma2_fit, k2_fit, w_fit)

    phi1_mode = -np.log2(sigma1_fit)
    phi2_mode = -np.log2(sigma2_fit)

    phi_smooth = np.linspace(phi_data.min() - 0.5, phi_data.max() + 0.5, 1000)
    M_gt_l_fit = bi_rr_cdf(phi_smooth, *popt)
    diam_mm_fit = 2.0 ** (-phi_smooth)

    rmse_cum_M = calc_rmse(bi_rr_cdf,popt,phi_data,M_gt_l_data) #Cum Mass Frac

    rr_cumulative = {
        "phi_data_sorted": phi_data_sorted,
        "diam_mm_data": diam_mm_data,
        "M_gt_l_data": M_gt_l_data,
        "phi_fit_sorted": phi_smooth,
        "diam_mm_fit": diam_mm_fit,
        "M_gt_l_fit": M_gt_l_fit,
    }

    summary = (
        f"BI-ROSIN-RAMMLER FIT (CUMULATIVE, automatic, best of {n_trials} attempts)\n"
        f"  w (coarse mass fraction) = {w_fit:.4f} ± {w_err:.4f}\n"
        f"  sigma_coarse = {sigma1_fit:.5f} mm (phi={phi1_mode:.3f})  ± {s1_err:.5f}\n"
        f"  k_coarse      = {k1_fit:.4f}  ± {k1_err:.4f}\n"
        f"  sigma_fine    = {sigma2_fit:.5f} mm (phi={phi2_mode:.3f})  ± {s2_err:.5f}\n"
        f"  k_fine        = {k2_fit:.4f}  ± {k2_err:.4f}\n"
        f"  RMSE    = {rmse_cum_M:.4f}\n"
        f"  Unit    = {unit}"

    )

    return {
        "params": {"phi_bin_width":phi_bin_width,"rmse (Cumulative Mass Fraction)":rmse_cum_M,"w": w_fit,"sigma_coarse (phi)":phi1_mode, "sigma_coarse_mm": sigma1_fit, "k_coarse": k1_fit,
                    "sigma_fine (phi)":phi2_mode, "sigma_fine_mm": sigma2_fit, "k_fine": k2_fit,
                    "w_se": w_err, "sigma_coarse_mm_se": s1_err, "k_coarse_se": k1_err,
                    "sigma_fine_mm_se": s2_err, "k_fine_se": k2_err},
        "cum_label": f"$\\sigma_1$={sigma1_fit:.3f} mm, $k_1$={k1_fit:.3f}, "
                     f"$\\sigma_2$={sigma2_fit:.3f} mm, $k_2$={k2_fit:.3f}",
        "summary_text": summary,
        "rr_cumulative": rr_cumulative,
    }


# ---------------------------------------------------------------------
# Bi-power-law
# ---------------------------------------------------------------------
def _fit_bi_power_law(arrays, clicks):
    unit = "Cumulative number fraction"
    Phi = arrays["phi"]
    d_mm = arrays["size_mm"]
    massp = arrays["weight_pct"]
    density = arrays["density"]
    phi_bin_width = arrays["phi_bin_width"]

    valid = ~np.isnan(d_mm) & ~np.isnan(massp) & ~np.isnan(Phi) & (d_mm > 0)
    Phi, d_mm, massp = Phi[valid], d_mm[valid], massp[valid]
    order = np.argsort(Phi)
    Phi, d_mm, massp = Phi[order], d_mm[order], massp[order]

    with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
        num_raw = massp / (density*(d_mm ** 3))
    num_raw[~np.isfinite(num_raw)] = 0.0
    no_data = num_raw / np.sum(num_raw)

    N_cum = np.cumsum(no_data)
    N_cum = N_cum / N_cum[-1]

    mask = N_cum > 0
    phi_masked = Phi[mask]
    N_masked = N_cum[mask]
    logN_masked = np.log10(N_masked)

    # Derive a crossover guess from the two peak clicks (offset outward
    # from each) since we only get peak clicks here, not hand-picked
    # crossovers as in the original pl_clciker.py.
    (phi_coarse, _), (phi_fine, _) = sorted(clicks, key=lambda pt: pt[0])
    offset_phi = 2.0
    lamc_guess = phi_coarse - offset_phi
    lamf_guess = phi_fine + offset_phi

    Df0_guess = 3.0
    Dc0_guess = 3.0
    p0 = [lamf_guess, lamc_guess, Df0_guess, Dc0_guess]
    lower = [-20, -20, 0.1, 0.1]
    upper = [20, 20, 15, 15]
    p0 = list(np.clip(p0, lower, upper))

    rng = np.random.default_rng(0)
    n_trials = 20
    best_fval = np.inf
    p_fit = None
    pcov_fit = None

    with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
        for trial in range(n_trials):
            if trial == 0:
                p0_trial = p0
            else:
                factors = rng.uniform(0.5, 1.8, size=2)
                offset_trial = offset_phi * rng.uniform(0.4, 2.0)
                lamc_t = np.clip(phi_coarse - offset_trial, lower[1], upper[1])
                lamf_t = np.clip(phi_fine + offset_trial, lower[0], upper[0])
                Df_t = np.clip(Df0_guess * factors[0], lower[2], upper[2])
                Dc_t = np.clip(Dc0_guess * factors[1], lower[3], upper[3])
                p0_trial = [lamf_t, lamc_t, Df_t, Dc_t]

            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("error", OptimizeWarning)
                    popt_trial, pcov_trial = curve_fit(
                        log_bi_power_law, phi_masked, logN_masked,
                        p0=p0_trial, method="lm", maxfev=10000,
                    )
            except (RuntimeError, OptimizeWarning):
                continue

            resid_trial = log_bi_power_law(phi_masked, *popt_trial) - logN_masked
            if not np.all(np.isfinite(resid_trial)):
                continue
            fval_trial = float(np.sum(resid_trial ** 2))#sum of squared residuals

            if fval_trial < best_fval:
                best_fval = fval_trial
                p_fit = popt_trial
                pcov_fit = pcov_trial

    if p_fit is None:
        raise RuntimeError(
            "All multistart attempts failed to converge from these clicks. "
            "Try clicking closer to each mode's peak."
        )

    rmse_log10N = calc_rmse(log_bi_power_law, p_fit, phi_masked, logN_masked)
    rmse_N = calc_rmse(bi_power_law, p_fit, phi_masked, N_masked)


    lambda_f, lambda_c, Df, Dc = p_fit

    lamf_err, lamc_err, Df_err, Dc_err = np.sqrt(np.diag(pcov_fit))
    if lambda_c > lambda_f:  # Errors must follow the branch swap below.
        lamf_err, lamc_err, Df_err, Dc_err = lamc_err, lamf_err, Dc_err, Df_err

    lambda_c, Dc, lambda_f, Df, _ = order_size(lambda_c, Dc, lambda_f, Df, phi=True)

    phi_smooth = np.linspace(Phi.min() - 1, Phi.max() + 1, 1000)
    with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
        y_total = bi_power_law(phi_smooth, *p_fit)

    summary = (
        f"BI-POWER-LAW FIT (best of {n_trials} multistart attempts)\n"
        f"  Constant density: {'Yes' if len(density) == 1 else 'No'}\n"
        f"  lambda_f = {lambda_f:.4g} phi  ± {lamf_err:.3f}\n"
        f"  lambda_c = {lambda_c:.4g} phi  ± {lamc_err:.3f}\n"
        f"  Df       = {Df:.3f}  ± {Df_err:.3f}\n"
        f"  Dc       = {Dc:.3f}  ± {Dc_err:.3f}\n"
        f"  RMSE (log10 N) = {rmse_log10N:.4f}\n"
        f"  RMSE (N) = {rmse_N:.4f}\n"
        f"  Unit     = {unit}"

    )

    return {
        "params": {"phi_bin_width":phi_bin_width,"rmse (N)": rmse_N,"rmse (log10N)":rmse_log10N,"lambda_f": lambda_f, "lambda_c": lambda_c, "Df": Df, "Dc": Dc,
                    "lambda_f_se": lamf_err, "lambda_c_se": lamc_err, "Df_se": Df_err, "Dc_se": Dc_err},
        "phi_smooth": phi_smooth,
        "y_total": y_total,
        "total_label": "Bi-power-law fit (cumulative N)",
        "summary_text": summary,
        # bi-power-law's natural axes (cumulative N vs phi, log-y) differ
        # from the other three models' mass-density bars — plot_tab
        # checks this flag to draw it on its own semilog panel.
        "is_cumulative": True,
        "cumulative_data": {"phi": Phi, "N_cum": N_cum},
    }


MODEL_FIT_FUNCS = {
    "bi_gaussian": _fit_bi_gaussian,
    "bi_lb_weibull": _fit_bi_weibull,
    "bi_rr_pdf": _fit_bi_rr,
    "bi_rr_cdf": _fit_bi_rr_cdf,
    "bi_power_law": _fit_bi_power_law,
}

MODEL_LABELS = {
    "bi_gaussian": "Bi-Gaussian",
    "bi_lb_weibull": "Bi-Length Biased Weibull",
    "bi_rr_pdf": "Bi-Rosin-Rammler (PDF)",
    "bi_rr_cdf": "Bi-Rosin-Rammler (Cumulative)",
    "bi_power_law": "Bi-power-law",
}


class FitWorker(QThread):
    """
    Fits every model in model_keys from the same set of clicks (pass
    an empty list for click-free models like bi_rr_cdf, which derives
    its own starting guess automatically). Emits progress per-model as
    each finishes (so partial results show up even if one model
    fails), then a final all_finished signal.
    """
    model_done = pyqtSignal(str, dict)     # (model_key, result)
    model_failed = pyqtSignal(str, str)    # (model_key, message)
    all_finished = pyqtSignal()

    def __init__(self, model_keys, arrays, clicks, parent=None):
        super().__init__(parent)
        self.model_keys = list(model_keys)
        self.arrays = arrays #"phi" bin centers in phi
        self.clicks = list(clicks)

    def run(self):
        for model_key in self.model_keys:
            fit_func = MODEL_FIT_FUNCS.get(model_key)
            if fit_func is None:
                self.model_failed.emit(model_key, f"Unknown model: '{model_key}'.")
                continue
            try:
                result = fit_func(self.arrays, self.clicks)
            except Exception as e:
                self.model_failed.emit(model_key, f"{type(e).__name__}: {e}")
                continue
            self.model_done.emit(model_key, result)

        if "cd_bi_power" in self.model_keys:
            print("Fitting with constant density.")
            self.arrays["density"]=[1.0]
            result = _fit_bi_power_law(self.arrays,self.clicks)
            self.model_done.emit("cd_bi_power",result)

        self.all_finished.emit()
