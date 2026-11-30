# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 E Douglas, University of Arizona and contributors
"""Reference implementation of the Monte Carlo cost-risk model (D15).

Vendored golden oracle for tests: a straight transcription of the
normative model description, kept deliberately simple and separate from
``bomgen.mc``. ``simulate()`` here and ``bomgen.mc.simulate`` must agree
bit-for-bit on the total-cost samples for the same items, n, rho and
seed.

NOTE: the feature spec referenced an external oracle attachment
(``reference_uncertainty_mc.py`` from the maintainer) that was not
delivered with the spec text; this file was written independently from
the spec's normative sections 2-3 and should be diffed against the
maintainer's copy when it is available.

Model (normative):
- split-normal marginal: with latent z ~ N(0,1),
  x = Best + sigma_plus*z for z >= 0, else Best + sigma_minus*z
- Gaussian copula, equicorrelation rho:
  z_j = sqrt(rho)*c + sqrt(1-rho)*e_j, c and e_j i.i.d. N(0,1)
- sampling order: rng = default_rng(seed); c = rng.standard_normal(n);
  e = rng.standard_normal((n, k))
- negative draws clipped to 0; totals are x.sum(axis=1)
"""
import numpy as np


def simulate(items, n=100_000, rho=0.3, seed=0):
    """Return (total_samples, per_spec_samples, clipped_fractions).

    items: iterable of (best, sigma_minus, sigma_plus) triples.
    """
    rng = np.random.default_rng(seed)
    k = len(items)
    c = rng.standard_normal(n)
    e = rng.standard_normal((n, k))
    z = np.sqrt(rho) * c[:, None] + np.sqrt(1.0 - rho) * e

    best = np.array([it[0] for it in items], dtype=np.float64)
    sigma_minus = np.array([it[1] for it in items], dtype=np.float64)
    sigma_plus = np.array([it[2] for it in items], dtype=np.float64)

    sigma = np.where(z >= 0.0, sigma_plus, sigma_minus)
    x = best + sigma * z
    clipped = (x < 0.0).mean(axis=0)
    x = np.clip(x, 0.0, None)
    return x.sum(axis=1), x, clipped
