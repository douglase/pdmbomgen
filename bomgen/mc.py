# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 E Douglas, University of Arizona and contributors
"""Monte Carlo cost-risk rollup for the spec-level budget (design D15).

Optional feature: numpy is imported lazily through :func:`_import_numpy`
so the core package keeps its openpyxl-only dependency footprint, the
import seam is monkeypatchable in tests, and a missing numpy degrades to
warning V20 instead of an ImportError.

Conventions
-----------
Best (Quote, else ROM, else WAG) is the **median** of each spec's cost
distribution; the ``Uncertainty`` cell gives standard (1-sigma)
uncertainties as the 16th/84th percentiles, astronomy-style
``x +sigma_plus/-sigma_minus``. The marginal distribution is a
**split-normal** ("dimidiated Gaussian"): with latent z ~ N(0, 1),

    x = Best + sigma_plus * z   if z >= 0
    x = Best + sigma_minus * z  otherwise

so the median is Best exactly and P16/P84 are Best -/+ sigma exactly;
symmetric sigma reduces to a normal. Specs are coupled by a Gaussian
copula with equicorrelation rho (z_j = sqrt(rho) c + sqrt(1 - rho) e_j).
The default rho = 0.3 is deliberately non-zero: ignoring inter-element
correlation understates total risk (Book's 20 % default; Smart's 63 %
"robust default", ICEAA 2014).
"""
from __future__ import annotations

import re

from bomgen import _parse_money  # circular-safe: bomgen imports mc lazily

__all__ = ["parse_uncertainty", "simulate", "UncertaintyError"]


def _import_numpy():
    """Import seam for the optional numpy dependency (monkeypatched in
    tests to simulate a missing install). Raises ImportError when numpy
    is absent."""
    import numpy
    return numpy


class UncertaintyError(ValueError):
    """An Uncertainty cell that does not match the grammar (or is a
    suspicious absolute value); ``hint`` carries the 'did you mean %?'
    suggestion when applicable."""

    def __init__(self, message: str, hint: str = ""):
        super().__init__(message)
        self.hint = hint


_NUM = r"\$?\d[\d,]*(?:\.\d+)?"
_SYM_RE = re.compile(rf"^(?:±|\+/-|\+-)?({_NUM})(%?)$")
_ASYM_RE = re.compile(rf"^\+({_NUM})(%?)/?-({_NUM})(%?)$")


def _number(tok: str) -> float:
    # a regex-matched NUMBER token always parses, so _parse_money's
    # None/non-finite branches cannot fire here
    value = _parse_money(tok)
    assert value is not None
    return value


def parse_uncertainty(cell: str, best: float) -> tuple[float, float]:
    """Parse an ``Uncertainty`` cell into absolute (sigma_minus, sigma_plus).

    Parameters
    ----------
    cell : str
        The raw cell text. Whitespace is allowed anywhere; numbers may
        carry ``$`` and thousands commas. Grammar (design D15)::

            cell      := "" | symmetric | asymmetric
            symmetric := [ "±" | "+/-" | "+-" ] NUMBER [ "%" ]
            asymmetric:= "+" NUMBER [ "%" ] [ "/" ] "-" NUMBER [ "%" ]

        A ``%`` makes the value relative to ``best``; in the asymmetric
        form a ``%`` on either side makes **both** sides relative.
    best : float
        The spec's Best estimate (the median), used for percentage
        values and the plausibility check.

    Returns
    -------
    tuple of float
        ``(sigma_minus, sigma_plus)`` in absolute currency, each >= 0.

    Raises
    ------
    UncertaintyError
        For cells that do not match the grammar (``TBD``, ``20K``,
        ``~20%``, one-sided ``+30%``), and for suspicious absolute
        values under 1 % of Best (``0.2`` probably meant ``20%``); the
        error's ``hint`` then suggests the percent form. Blank cells are
        a caller decision (default or exact) and raise ValueError here.

    Notes
    -----
    Sigma values are standard uncertainties: Best - sigma_minus and
    Best + sigma_plus are the 16th and 84th percentiles.
    """
    compact = re.sub(r"\s+", "", cell or "")
    if not compact:
        raise ValueError("blank uncertainty cell: caller applies the default")
    m = _SYM_RE.match(compact)
    if m:
        val, pct = _number(m.group(1)), m.group(2) == "%"
        sig = best * val / 100.0 if pct else val
        if not pct and val != 0 and best > 0 and val < 0.01 * best:
            raise UncertaintyError(
                f"absolute uncertainty {val:g} is under 1% of Best {best:g}",
                hint=f"did you mean {val:g}%?")
        return (sig, sig)
    m = _ASYM_RE.match(compact)
    if m:
        plus_v, plus_pct = _number(m.group(1)), m.group(2) == "%"
        minus_v, minus_pct = _number(m.group(3)), m.group(4) == "%"
        if plus_pct or minus_pct:  # % on either side makes both relative
            return (best * minus_v / 100.0, best * plus_v / 100.0)
        if best > 0 and 0 < max(plus_v, minus_v) < 0.01 * best:
            raise UncertaintyError(
                f"absolute uncertainties +{plus_v:g}/-{minus_v:g} are under "
                f"1% of Best {best:g}",
                hint=f"did you mean +{plus_v:g}%/-{minus_v:g}%?")
        return (minus_v, plus_v)
    raise UncertaintyError(f"unrecognized uncertainty {cell!r}")


_PCTS = (5, 16, 50, 70, 80, 84, 90, 95)


def simulate(items: list[dict], n: int = 100_000, rho: float = 0.3,
             rng: "int | object | None" = 0) -> dict:
    """Monte Carlo rollup of split-normal spec costs under equicorrelation.

    Parameters
    ----------
    items : list of dict
        One record per costed spec:
        ``{"spec": str, "best": float, "sigma_minus": float,
        "sigma_plus": float}`` (sigmas absolute, from
        :func:`parse_uncertainty`).
    n : int
        Number of Monte Carlo samples (default 100_000).
    rho : float
        Equicorrelation of the Gaussian copula, ``0 <= rho < 1``
        (default 0.3; see module notes for why not 0).
    rng : int or numpy.random.Generator or None
        Seed or generator, normalized with
        ``numpy.random.default_rng(rng)`` (SPEC 7). The packaged default
        is the fixed seed 0 so CI builds are reproducible.

    Returns
    -------
    dict
        ``total``: mean, std (population, ``ddof=0``), P5/P16/P50/P70/
        P80/P84/P90/P95 (``np.percentile`` with ``method="linear"``),
        and ``scurve`` (P1..P99 as ``[{"p", "cost"}, ...]``).
        ``specs``: the same percentiles per spec plus ``share`` (its
        share of var(total): cov(x_j, total)/var(total), summing to 1)
        and ``clipped`` (fraction of draws clipped at 0).
        ``total_samples``: the raw total ndarray, and ``spec_samples``:
        the raw ``(n, k)`` draw matrix (column ``j`` belongs to
        ``items[j]``), kept so callers can form partial sums — e.g. the
        spend-timeline envelope — from the same correlated draws
        (callers strip both before serializing).

    Raises
    ------
    ValueError
        If ``rho`` is outside ``[0, 1)`` or ``items`` is empty.

    Notes
    -----
    Sampling order is normative for reproducibility: a generator from
    ``default_rng``, then ``c = rng.standard_normal(n)``, then
    ``e = rng.standard_normal((n, k))``; latent
    ``z = sqrt(rho) c + sqrt(1 - rho) e``; the split-normal transform;
    negative draws clipped to 0 (clipped fraction recorded per spec);
    totals summed with ``x.sum(axis=1)``.
    """
    np = _import_numpy()
    if not 0 <= rho < 1:
        raise ValueError(f"mc_correlation must satisfy 0 <= rho < 1, got {rho}")
    if not items:
        raise ValueError("no costed specs to simulate")
    gen = np.random.default_rng(rng)
    k = len(items)
    best = np.array([it["best"] for it in items], dtype=np.float64)
    sm = np.array([it["sigma_minus"] for it in items], dtype=np.float64)
    sp = np.array([it["sigma_plus"] for it in items], dtype=np.float64)

    c = gen.standard_normal(n)
    e = gen.standard_normal((n, k))
    z = np.sqrt(rho) * c[:, None] + np.sqrt(1.0 - rho) * e
    x = best + np.where(z >= 0.0, sp, sm) * z
    clipped = (x < 0.0).mean(axis=0)
    x = np.clip(x, 0.0, None)
    total = x.sum(axis=1)

    def stats(a):
        pct = np.percentile(a, _PCTS, method="linear")
        return {"mean": float(a.mean()),
                "std": float(a.std(ddof=0)),  # population std
                **{f"p{q}": float(v) for q, v in zip(_PCTS, pct)}}

    var_total = total.var(ddof=0)
    tc = total - total.mean()
    specs_out = []
    for j, it in enumerate(items):
        s = stats(x[:, j])
        cov = float((x[:, j] - x[:, j].mean()) @ tc) / n
        s.update({
            "spec": it["spec"], "best": float(best[j]),
            "sigmaMinus": float(sm[j]), "sigmaPlus": float(sp[j]),
            "share": float(cov / var_total) if var_total > 0 else 0.0,
            "clipped": float(clipped[j]),
        })
        specs_out.append(s)

    scurve_p = np.arange(1, 100)
    scurve_v = np.percentile(total, scurve_p, method="linear")
    out = stats(total)
    out["scurve"] = [{"p": int(p), "cost": float(v)}
                     for p, v in zip(scurve_p, scurve_v)]
    return {"total": out, "specs": specs_out, "total_samples": total,
            "spec_samples": x}
