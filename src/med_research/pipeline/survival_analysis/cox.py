"""Cox proportional hazards regression and model diagnostics.

The Cox model writes the hazard of subject ``i`` as

    h_i(t) = h_0(t) * exp(x_i' beta)

where ``h_0`` is an unspecified baseline hazard. Estimation maximises the
partial likelihood with Newton-Raphson. Tied event times use the Efron
approximation by default (Breslow is available). Covariates are internally
centred and scaled for numerical stability; coefficients, standard errors and
hazard ratios are reported back on the original unit scale, and the baseline
hazard corresponds to the sample mean of each covariate (as in lifelines).

Inference includes per-coefficient Wald tests, the global Wald, likelihood
ratio and score tests, Harrell's concordance index, the Breslow baseline
cumulative hazard, and a proportional-hazards check: the exact score test for
a time-varying coefficient (a covariate x time interaction evaluated with
risk-set moments at each event time), per covariate and jointly.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, TypedDict

import numpy as np
from scipy import stats

from med_research.pipeline.survival_analysis.data import validate_survival_arrays

TIE_METHODS = ("efron", "breslow")
PH_TRANSFORMS = ("log", "rank")


class CoxCoefficient(TypedDict):
    """One estimated coefficient on the original covariate scale."""

    name: str
    coef: float
    se: float
    z: float
    pval: float
    hazard_ratio: float
    ci_lower: float
    ci_upper: float


class CoxTest(TypedDict):
    """A global test or a multi-parameter Wald test."""

    name: str
    statistic: float
    df: int
    pval: float


class BaselinePoint(TypedDict):
    """Breslow baseline cumulative hazard at one event time."""

    time: float
    cumulative_hazard: float
    survival: float


class CovariateScale(TypedDict):
    """Centre and scale used internally for one covariate."""

    name: str
    mean: float
    sd: float


class CoxFit(TypedDict, total=False):
    """Cox proportional hazards fit with diagnostics."""

    n: int
    n_events: int
    n_covariates: int
    ties: str
    coefficients: list[CoxCoefficient]
    scaling: list[CovariateScale]
    log_likelihood: float
    log_likelihood_null: float
    iterations: int
    converged: bool
    wald: CoxTest
    likelihood_ratio: CoxTest
    score: CoxTest
    concordance: float | None
    baseline: list[BaselinePoint]
    notes: list[str]


class PHCovariateTest(TypedDict, total=False):
    """One covariate's proportional-hazards test."""

    name: str
    statistic: float
    pval: float
    error: str


class PHTestResult(TypedDict, total=False):
    """Proportional-hazards diagnostics for a Cox model."""

    transform: str
    per_covariate: list[PHCovariateTest]
    global_test: CoxTest
    notes: list[str]


@dataclass(frozen=True)
class _CoxCore:
    """Internal fit shared by the public API and PH diagnostics."""

    names: tuple[str, ...]
    beta: np.ndarray
    se: np.ndarray
    covariance: np.ndarray
    ll: float
    ll_null: float
    score_statistic: float
    iterations: int
    converged: bool
    means: np.ndarray
    sds: np.ndarray


def _design_from_covariates(
    covariates: Mapping[str, Sequence[float]],
) -> tuple[list[str], np.ndarray]:
    names = list(covariates)
    if not names:
        raise ValueError("at least one covariate is required")
    columns: list[np.ndarray] = []
    length: int | None = None
    for name in names:
        column = np.asarray(covariates[name], dtype=float)
        if column.ndim != 1:
            raise ValueError(f"covariate {name!r} must be one-dimensional")
        if length is None:
            length = column.size
        elif column.size != length:
            raise ValueError("covariates must all have the same length")
        columns.append(column)
    return names, np.column_stack(columns)


def _cox_terms(
    times: np.ndarray,
    events: np.ndarray,
    design: np.ndarray,
    beta: np.ndarray,
    ties: str,
) -> tuple[float, np.ndarray, np.ndarray]:
    """Return the partial log-likelihood, score and information at ``beta``."""

    p = design.shape[1]
    eta = design @ beta
    weights = np.exp(eta)
    log_likelihood = float(eta[events].sum())
    score = design[events].sum(axis=0)
    information = np.zeros((p, p))

    for event_time in np.unique(times[events]):
        at_risk = times >= event_time
        tied = (times == event_time) & events
        deaths = int(tied.sum())

        risk_design = design[at_risk]
        risk_weights = weights[at_risk]
        risk_total = float(risk_weights.sum())
        risk_mean = (risk_weights[:, None] * risk_design).sum(axis=0) / risk_total
        risk_second = (
            risk_weights[:, None, None] * risk_design[:, :, None] * risk_design[:, None, :]
        ).sum(axis=0) / risk_total

        event_design = design[tied]
        event_weights = weights[tied]
        event_total = float(event_weights.sum())
        event_mean = (event_weights[:, None] * event_design).sum(axis=0) / event_total
        event_second = (
            event_weights[:, None, None] * event_design[:, :, None] * event_design[:, None, :]
        ).sum(axis=0) / event_total

        if ties == "breslow":
            log_likelihood -= deaths * math.log(risk_total)
            score -= deaths * risk_mean
            information += deaths * (risk_second - np.outer(risk_mean, risk_mean))
            continue

        for index in range(deaths):
            fraction = index / deaths
            denominator = risk_total - fraction * event_total
            numerator = risk_total * risk_mean - fraction * event_total * event_mean
            log_likelihood -= math.log(denominator)
            score -= numerator / denominator
            information += (
                risk_total * risk_second - fraction * event_total * event_second
            ) / denominator - np.outer(numerator, numerator) / denominator**2

    return log_likelihood, score, information


def _solve(matrix: np.ndarray, vector: np.ndarray) -> np.ndarray:
    """Solve ``matrix @ x = vector``, falling back to a pseudo-inverse."""

    try:
        return np.linalg.solve(matrix, vector)
    except np.linalg.LinAlgError:
        return np.linalg.pinv(matrix) @ vector


def _quadratic(vector: np.ndarray, matrix: np.ndarray) -> float:
    return float(vector @ _solve(matrix, vector))


def _fit_cox(
    times: np.ndarray,
    events: np.ndarray,
    design: np.ndarray,
    names: Sequence[str],
    *,
    ties: str,
    max_iter: int,
    tol: float,
) -> _CoxCore:
    """Newton-Raphson fit of the Cox partial likelihood."""

    n, p = design.shape
    if p == 0:
        raise ValueError("at least one covariate is required")
    if n != times.size:
        raise ValueError("design rows must match the number of subjects")
    if not np.all(np.isfinite(design)):
        raise ValueError("covariates must be finite")
    observed_events = int(events.sum())
    if observed_events <= p:
        raise ValueError(
            f"{observed_events} observed events are not enough to estimate {p} covariates"
        )

    order = np.argsort(times, kind="stable")
    sorted_times = times[order]
    sorted_events = events[order]
    sorted_design = design[order]

    means = sorted_design.mean(axis=0)
    sds = sorted_design.std(axis=0, ddof=1)
    constant = [name for name, sd in zip(names, sds, strict=True) if not sd > 0]
    if constant:
        raise ValueError(f"covariate(s) are constant: {', '.join(constant)}")
    standardized = (sorted_design - means) / sds
    if np.linalg.matrix_rank(standardized) < p:
        raise ValueError("covariates are collinear; the Cox model is not identifiable")

    beta = np.zeros(p)
    log_likelihood, score, information = _cox_terms(
        sorted_times, sorted_events, standardized, beta, ties
    )
    log_likelihood_null = log_likelihood
    score_null = score
    information_null = information
    converged = False
    iterations = 0
    for _ in range(max_iter):
        iterations += 1
        step = _solve(information, score)
        if not np.all(np.isfinite(step)):
            raise ValueError("the Cox model is unstable; check covariate scaling and separation")
        scale = 1.0
        accepted = False
        while scale > 1e-8:
            candidate = beta + scale * step
            candidate_ll, candidate_score, candidate_information = _cox_terms(
                sorted_times, sorted_events, standardized, candidate, ties
            )
            if np.isfinite(candidate_ll) and candidate_ll >= log_likelihood - 1e-10:
                accepted = True
                break
            scale /= 2.0
        if not accepted:
            break
        change = np.max(np.abs(candidate - beta))
        beta = candidate
        log_likelihood = candidate_ll
        score = candidate_score
        information = candidate_information
        if change < tol:
            converged = True
            break

    try:
        covariance_standardized = np.linalg.inv(information)
    except np.linalg.LinAlgError as exc:
        raise ValueError(
            "the Cox information matrix is singular; covariates are collinear"
        ) from exc
    if np.any(np.diag(covariance_standardized) <= 0):
        raise ValueError("the Cox information matrix is not positive definite")

    return _CoxCore(
        names=tuple(names),
        beta=beta / sds,
        se=np.sqrt(np.diag(covariance_standardized)) / sds,
        covariance=covariance_standardized / np.outer(sds, sds),
        ll=log_likelihood,
        ll_null=log_likelihood_null,
        score_statistic=max(0.0, _quadratic(score_null, information_null)),
        iterations=iterations,
        converged=converged,
        means=means,
        sds=sds,
    )


def concordance_index(
    times: Sequence[float],
    events: Sequence[bool | int],
    risk_scores: Sequence[float],
) -> float | None:
    """Harrell's concordance index for a risk score.

    A pair is comparable when the earlier subject has an observed event (or,
    for tied times, exactly one of the two has an event). Concordant pairs get
    a higher risk score for the subject with the shorter event time; tied risk
    scores count as half. Returns ``None`` when no pair is comparable.
    """

    time_array, event_array = validate_survival_arrays(times, events)
    risk = np.asarray(risk_scores, dtype=float)
    if risk.ndim != 1 or risk.size != time_array.size:
        raise ValueError("risk_scores must be one-dimensional and match the times length")
    if not np.all(np.isfinite(risk)):
        raise ValueError("risk_scores must be finite")

    concordant = 0.0
    comparable = 0
    n = time_array.size
    for i in range(n):
        for j in range(i + 1, n):
            if time_array[i] == time_array[j]:
                if event_array[i] and not event_array[j]:
                    case, control = i, j
                elif event_array[j] and not event_array[i]:
                    case, control = j, i
                else:
                    continue
            elif time_array[i] < time_array[j]:
                if not event_array[i]:
                    continue
                case, control = i, j
            else:
                if not event_array[j]:
                    continue
                case, control = j, i
            comparable += 1
            if risk[case] > risk[control]:
                concordant += 1.0
            elif risk[case] == risk[control]:
                concordant += 0.5
    return concordant / comparable if comparable else None


def _baseline_hazard(
    times: np.ndarray, events: np.ndarray, linear_predictor: np.ndarray
) -> list[BaselinePoint]:
    """Breslow baseline hazard at the mean covariates (log-sum-exp safe)."""

    points: list[BaselinePoint] = []
    cumulative = 0.0
    for event_time in np.unique(times[events]):
        at_risk = times >= event_time
        deaths = int(np.sum((times == event_time) & events))
        eta = linear_predictor[at_risk]
        maximum = float(eta.max())
        log_risk = maximum + math.log(float(np.exp(eta - maximum).sum()))
        cumulative += deaths * math.exp(-log_risk)
        points.append(
            {
                "time": float(event_time),
                "cumulative_hazard": cumulative,
                "survival": math.exp(-cumulative),
            }
        )
    return points


def cox_ph(
    times: Sequence[float],
    events: Sequence[bool | int],
    covariates: Mapping[str, Sequence[float]],
    *,
    ties: str = "efron",
    max_iter: int = 50,
    tol: float = 1e-8,
    include_baseline: bool = True,
) -> CoxFit:
    """Fit a Cox proportional hazards model and return a JSON-ready report.

    Args:
        times: Follow-up durations.
        events: Event indicators.
        covariates: Mapping from covariate name to aligned values.
        ties: ``"efron"`` (default) or ``"breslow"``.
        max_iter: Newton-Raphson iteration cap.
        tol: Convergence tolerance on the largest coefficient change.
        include_baseline: Include the Breslow baseline hazard.

    Raises:
        ValueError: Invalid input, constant/collinear covariates, or more
            covariates than observed events.
    """

    if ties not in TIE_METHODS:
        raise ValueError(f"Unknown tie method: {ties!r} (use efron or breslow)")
    if max_iter < 1:
        raise ValueError("max_iter must be at least 1")
    if tol <= 0:
        raise ValueError("tol must be positive")
    time_array, event_array = validate_survival_arrays(times, events)
    names, design = _design_from_covariates(covariates)
    if design.shape[0] != time_array.size:
        raise ValueError("covariates must have one value per subject")

    core = _fit_cox(
        time_array,
        event_array,
        design,
        names,
        ties=ties,
        max_iter=max_iter,
        tol=tol,
    )

    z_alpha = float(stats.norm.ppf(0.975))
    coefficients: list[CoxCoefficient] = []
    for index, name in enumerate(core.names):
        coefficient = float(core.beta[index])
        se = float(core.se[index])
        z_value = coefficient / se
        coefficients.append(
            {
                "name": name,
                "coef": coefficient,
                "se": se,
                "z": z_value,
                "pval": float(2.0 * stats.norm.sf(abs(z_value))),
                "hazard_ratio": math.exp(coefficient),
                "ci_lower": math.exp(coefficient - z_alpha * se),
                "ci_upper": math.exp(coefficient + z_alpha * se),
            }
        )

    df = len(names)
    wald_statistic = max(0.0, _quadratic(core.beta, core.covariance))
    lr_statistic = max(0.0, 2.0 * (core.ll - core.ll_null))
    notes: list[str] = []
    if not core.converged:
        notes.append(
            f"Newton-Raphson did not converge in {core.iterations} iterations; "
            "estimates may be unreliable."
        )
    if any(abs(entry["coef"]) > 15 or entry["se"] > 10 for entry in coefficients):
        notes.append(
            "A coefficient or standard error is very large; sparse data or separation is possible."
        )
    notes.append(
        "Cox hazard ratios are associations estimated under proportional hazards, "
        "not causal or clinical conclusions."
    )

    result: CoxFit = {
        "n": int(time_array.size),
        "n_events": int(event_array.sum()),
        "n_covariates": df,
        "ties": ties,
        "coefficients": coefficients,
        "scaling": [
            {"name": name, "mean": float(mean), "sd": float(sd)}
            for name, mean, sd in zip(core.names, core.means, core.sds, strict=True)
        ],
        "log_likelihood": core.ll,
        "log_likelihood_null": core.ll_null,
        "iterations": core.iterations,
        "converged": core.converged,
        "wald": {
            "name": "wald",
            "statistic": wald_statistic,
            "df": df,
            "pval": float(stats.chi2.sf(wald_statistic, df)),
        },
        "likelihood_ratio": {
            "name": "likelihood_ratio",
            "statistic": lr_statistic,
            "df": df,
            "pval": float(stats.chi2.sf(lr_statistic, df)),
        },
        "score": {
            "name": "score",
            "statistic": core.score_statistic,
            "df": df,
            "pval": float(stats.chi2.sf(core.score_statistic, df)),
        },
        "concordance": concordance_index(
            time_array, event_array, (design - core.means) @ core.beta
        ),
        "notes": notes,
    }
    if include_baseline:
        result["baseline"] = _baseline_hazard(
            time_array, event_array, (design - core.means) @ core.beta
        )
    return result


def predict_survival(
    fit: CoxFit,
    covariates: Mapping[str, float],
    times: Sequence[float],
) -> list[float]:
    """Predicted survival ``S(t | x) = exp(-H_0(t) * exp(eta))``.

    The baseline hazard corresponds to the sample mean of each covariate, so
    ``eta`` is the deviation of the supplied profile from that mean.
    """

    baseline = fit.get("baseline", [])
    if not baseline:
        raise ValueError("fit has no baseline hazard; pass include_baseline=True")
    coefficients = {entry["name"]: entry["coef"] for entry in fit.get("coefficients", [])}
    scaling = {entry["name"]: entry for entry in fit.get("scaling", [])}
    unknown = sorted(set(covariates) - set(coefficients))
    if unknown:
        raise ValueError(f"Unknown covariates: {', '.join(unknown)}")
    missing = sorted(set(coefficients) - set(covariates))
    if missing:
        raise ValueError(f"Missing covariates: {', '.join(missing)}")
    linear_predictor = sum(
        coefficients[name] * (covariates[name] - scaling[name]["mean"]) for name in coefficients
    )
    relative = math.exp(linear_predictor)

    predictions: list[float] = []
    for time in times:
        if not math.isfinite(time) or time < 0:
            raise ValueError("times must be finite and non-negative")
        cumulative = 0.0
        for point in baseline:
            if point["time"] > time:
                break
            cumulative = point["cumulative_hazard"]
        predictions.append(math.exp(-cumulative * relative))
    return predictions


def schoenfeld_residuals(
    times: Sequence[float],
    events: Sequence[bool | int],
    covariates: Mapping[str, Sequence[float]],
    *,
    ties: str = "efron",
) -> list[dict[str, Any]]:
    """Aggregated Schoenfeld residuals per distinct event time.

    Each row holds the score contribution of that event time,
    ``sum_events x_i - sum_l (R*xbar_R - (l/d)*D*xbar_D) / (R - (l/d)*D)``,
    which is the residual checked for a trend against time when assessing
    proportional hazards.
    """

    if ties not in TIE_METHODS:
        raise ValueError(f"Unknown tie method: {ties!r} (use efron or breslow)")
    time_array, event_array = validate_survival_arrays(times, events)
    names, design = _design_from_covariates(covariates)
    if design.shape[0] != time_array.size:
        raise ValueError("covariates must have one value per subject")
    core = _fit_cox(
        time_array,
        event_array,
        design,
        names,
        ties=ties,
        max_iter=50,
        tol=1e-8,
    )
    eta = (design - core.means) @ core.beta
    weights = np.exp(eta)

    rows: list[dict[str, Any]] = []
    for event_time in np.unique(time_array[event_array]):
        at_risk = time_array >= event_time
        tied = (time_array == event_time) & event_array
        deaths = int(tied.sum())
        risk_total = float(weights[at_risk].sum())
        risk_design = design[at_risk]
        risk_weights = weights[at_risk]
        risk_mean = (risk_weights[:, None] * risk_design).sum(axis=0) / risk_total
        event_total = float(weights[tied].sum())
        event_design = design[tied]
        event_weights = weights[tied]
        event_mean = (event_weights[:, None] * event_design).sum(axis=0) / event_total

        residual = event_design.sum(axis=0)
        if ties == "breslow":
            residual -= deaths * risk_mean
        else:
            for index in range(deaths):
                fraction = index / deaths
                denominator = risk_total - fraction * event_total
                numerator = risk_total * risk_mean - fraction * event_total * event_mean
                residual -= numerator / denominator
        rows.append(
            {
                "time": float(event_time),
                "n_events": deaths,
                "residuals": {
                    name: float(value) for name, value in zip(names, residual, strict=True)
                },
            }
        )
    return rows


def _time_transform(times: np.ndarray, transform: str) -> np.ndarray:
    if transform == "log":
        return np.log1p(times)
    if transform == "rank":
        return stats.rankdata(times) / (times.size + 1.0)
    raise ValueError(f"Unknown time transform: {transform!r} (use log or rank)")


def proportional_hazards_test(
    times: Sequence[float],
    events: Sequence[bool | int],
    covariates: Mapping[str, Sequence[float]],
    *,
    transform: str = "log",
    ties: str = "efron",
    max_iter: int = 50,
    tol: float = 1e-8,
) -> PHTestResult:
    """Score test for a time-varying coefficient ``x_k * g(t)``.

    The null Cox model is fitted first. At each event time ``u`` the
    time-dependent interaction is ``g(u)`` for *every* at-risk subject; using
    each subject's own observed time would leak the outcome into the design.
    With ``r_i`` the Schoenfeld residual of event ``i``:

    * score ``U_k = sum_i g(t_i) * r_ik``,
    * information ``I_dd[k, l] = sum_i g(t_i)^2 * d_i * Cov_R(x_k, x_l)``,
    * cross information ``I_db[k, l] = sum_i g(t_i) * d_i * Cov_R(x_k, x_l)``,
    * profile information ``I_dd - I_db' I_beta^-1 I_db``.

    ``U_k^2 / profile[k, k]`` is the one-df test per covariate and
    ``U' profile^-1 U`` the joint p-df test. This is the exact score test that
    Grambsch-Therneau approximate. ``g(t)`` is ``log(1 + t)`` (``"log"``) or
    the scaled rank of ``t`` (``"rank"``).
    """

    if ties not in TIE_METHODS:
        raise ValueError(f"Unknown tie method: {ties!r} (use efron or breslow)")
    if transform not in PH_TRANSFORMS:
        raise ValueError(f"Unknown time transform: {transform!r} (use log or rank)")
    time_array, event_array = validate_survival_arrays(times, events)
    names, design = _design_from_covariates(covariates)
    if design.shape[0] != time_array.size:
        raise ValueError("covariates must have one value per subject")
    if not np.any(event_array):
        raise ValueError("at least one event is required")

    core = _fit_cox(
        time_array,
        event_array,
        design,
        names,
        ties=ties,
        max_iter=max_iter,
        tol=tol,
    )
    standardized = (design - core.means) / core.sds
    covariance = core.covariance * np.outer(core.sds, core.sds)
    weights = np.exp((design - core.means) @ core.beta)

    transformed = _time_transform(time_array, transform)
    transformed = transformed - transformed.mean()

    p = len(names)
    score = np.zeros(p)
    information_dd = np.zeros((p, p))
    information_db = np.zeros((p, p))
    for event_time in np.unique(time_array[event_array]):
        at_risk = time_array >= event_time
        tied = (time_array == event_time) & event_array
        deaths = int(tied.sum())
        g_value = float(transformed[tied][0])

        risk_weights = weights[at_risk]
        risk_design = standardized[at_risk]
        risk_total = float(risk_weights.sum())
        risk_mean = (risk_weights[:, None] * risk_design).sum(axis=0) / risk_total
        risk_second = (
            risk_weights[:, None, None] * risk_design[:, :, None] * risk_design[:, None, :]
        ).sum(axis=0) / risk_total
        risk_covariance = deaths * (risk_second - np.outer(risk_mean, risk_mean))

        score += g_value * (standardized[tied].sum(axis=0) - deaths * risk_mean)
        information_dd += g_value**2 * risk_covariance
        information_db += g_value * risk_covariance

    profile = information_dd - information_db @ covariance @ information_db.T
    per_covariate: list[PHCovariateTest] = []
    for index, name in enumerate(names):
        denominator = float(profile[index, index])
        if denominator <= 0 or not math.isfinite(denominator):
            per_covariate.append(
                {
                    "name": name,
                    "error": "no time variation is available to test proportional hazards",
                }
            )
            continue
        statistic = float(score[index] ** 2 / denominator)
        per_covariate.append(
            {
                "name": name,
                "statistic": statistic,
                "pval": float(stats.chi2.sf(statistic, 1)),
            }
        )

    result: PHTestResult = {"transform": transform, "per_covariate": per_covariate}
    if np.allclose(profile, 0.0):
        result["notes"] = ["The profile information is zero; the global test is undefined."]
        return result
    statistic = max(0.0, _quadratic(score, profile))
    result["global_test"] = {
        "name": "global_ph",
        "statistic": statistic,
        "df": p,
        "pval": float(stats.chi2.sf(statistic, p)),
    }
    return result
