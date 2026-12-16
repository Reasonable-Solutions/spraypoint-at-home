//! Sparse-aware Two-Phase Simplex LP solver (zero external dependencies).
//!
//! Solves linear programs in general form:
//!   minimize    c^T x
//!   subject to  A_eq x = b_eq
//!               A_ub x <= b_ub
//!               x >= 0
//!
//! Uses Dantzig's steepest-cost pivot selection with automatic Bland's rule
//! anti-cycling fallback and sparse row-elimination skipping zero entries.

#[derive(Clone, Debug)]
pub struct LpProblem {
    pub num_vars: usize,
    pub c: Vec<f64>,
    /// Equality rows: `(entries: Vec<(col, coeff)>, rhs)`
    pub eq_rows: Vec<(Vec<(usize, f64)>, f64)>,
    /// Upper-bound inequality rows `a^T x <= rhs`: `(entries, rhs)`
    pub ub_rows: Vec<(Vec<(usize, f64)>, f64)>,
}

#[derive(Clone, Debug)]
pub struct LpSolution {
    pub x: Vec<f64>,
    pub objective: f64,
    pub pivots: usize,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum LpError {
    Infeasible,
    Unbounded,
    IterationLimit,
    InvalidInput(&'static str),
}

impl std::fmt::Display for LpError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Infeasible => write!(f, "LP is infeasible"),
            Self::Unbounded => write!(f, "LP is unbounded"),
            Self::IterationLimit => write!(f, "LP exceeded pivot iteration limit"),
            Self::InvalidInput(msg) => write!(f, "invalid LP input: {msg}"),
        }
    }
}

impl std::error::Error for LpError {}

const EPS: f64 = 1e-10;
const PIVOT_TOL: f64 = 1e-11;

pub fn solve_lp(prob: &LpProblem) -> Result<LpSolution, LpError> {
    let n = prob.num_vars;
    if prob.c.len() != n {
        return Err(LpError::InvalidInput("objective length != num_vars"));
    }
    let m_eq = prob.eq_rows.len();
    let m_ub = prob.ub_rows.len();
    let m = m_eq + m_ub;
    if m == 0 {
        // Unconstrained x >= 0
        for &ci in &prob.c {
            if ci < -EPS {
                return Err(LpError::Unbounded);
            }
        }
        return Ok(LpSolution {
            x: vec![0.0; n],
            objective: 0.0,
            pivots: 0,
        });
    }

    // Build standard-form rows with non-negative RHS:
    //   x_0..x_{n-1} : original variables
    //   slack/surplus columns for ub_rows
    //   artificial columns for eq_rows and ub_rows with negative original RHS
    struct RowSpec {
        entries: Vec<(usize, f64)>,
        rhs: f64,
        slack_col: Option<(usize, f64)>, // (col, +1 or -1)
        art_col: Option<usize>,
    }

    let mut total_cols = n;
    let mut rows: Vec<RowSpec> = Vec::with_capacity(m);

    // 1. Upper-bound rows: a^T x <= b
    for (entries, rhs) in &prob.ub_rows {
        let slack = total_cols;
        total_cols += 1;
        if *rhs >= -1e-14 {
            rows.push(RowSpec {
                entries: entries.clone(),
                rhs: rhs.max(0.0),
                slack_col: Some((slack, 1.0)),
                art_col: None,
            });
        } else {
            // Flip sign: -a^T x - s + art = -rhs > 0
            let art = total_cols;
            total_cols += 1;
            let flipped = entries.iter().map(|&(c, v)| (c, -v)).collect();
            rows.push(RowSpec {
                entries: flipped,
                rhs: -rhs,
                slack_col: Some((slack, -1.0)),
                art_col: Some(art),
            });
        }
    }

    // 2. Equality rows: a^T x = b
    for (entries, rhs) in &prob.eq_rows {
        let art = total_cols;
        total_cols += 1;
        if *rhs >= 0.0 {
            rows.push(RowSpec {
                entries: entries.clone(),
                rhs: *rhs,
                slack_col: None,
                art_col: Some(art),
            });
        } else {
            let flipped = entries.iter().map(|&(c, v)| (c, -v)).collect();
            rows.push(RowSpec {
                entries: flipped,
                rhs: -rhs,
                slack_col: None,
                art_col: Some(art),
            });
        }
    }

    let mut is_art = vec![false; total_cols];
    let mut basis = vec![0usize; m];
    let width = total_cols + 1; // last column is RHS
    let mut tab = vec![vec![0.0f64; width]; m + 1];

    for (r, spec) in rows.iter().enumerate() {
        for &(col, val) in &spec.entries {
            if col >= n {
                return Err(LpError::InvalidInput("column index out of bounds"));
            }
            tab[r][col] += val;
        }
        if let Some((sc, sign)) = spec.slack_col {
            tab[r][sc] = sign;
        }
        if let Some(ac) = spec.art_col {
            tab[r][ac] = 1.0;
            is_art[ac] = true;
            basis[r] = ac;
        } else if let Some((sc, _)) = spec.slack_col {
            basis[r] = sc;
        }
        tab[r][total_cols] = spec.rhs;
    }

    let max_pivots = (m + total_cols).saturating_mul(25).max(10_000);
    let mut total_pivots = 0usize;

    // Phase I: minimize sum of artificial variables
    let has_art = is_art.iter().any(|&a| a);
    if has_art {
        // Objective row = sum of artificial vars; eliminate basic artificials by subtracting their rows
        for col in 0..total_cols {
            tab[m][col] = if is_art[col] { 1.0 } else { 0.0 };
        }
        tab[m][total_cols] = 0.0;
        {
            let (rows, obj_part) = tab.split_at_mut(m);
            let obj_row = &mut obj_part[0];
            for (r, row) in rows.iter().enumerate() {
                if is_art[basis[r]] {
                    for (oc, &rc) in obj_row.iter_mut().zip(row.iter()).take(width) {
                        *oc -= rc;
                    }
                }
            }
        }
        total_pivots += simplex_loop(&mut tab, &mut basis, total_cols, &[], max_pivots)?;
        let phase1_obj = -tab[m][total_cols];
        if phase1_obj > 1e-6 {
            return Err(LpError::Infeasible);
        }

        // Drive any zero-valued artificial variables out of the basis if a non-artificial column has non-zero pivot
        for r in 0..m {
            if is_art[basis[r]] {
                let mut pivot_col = None;
                let mut best_abs = PIVOT_TOL;
                for c in 0..total_cols {
                    if !is_art[c] && tab[r][c].abs() > best_abs {
                        best_abs = tab[r][c].abs();
                        pivot_col = Some(c);
                    }
                }
                if let Some(enter) = pivot_col {
                    pivot(&mut tab, &mut basis, r, enter, total_cols);
                    total_pivots += 1;
                }
            }
        }
    }

    // Phase II: set original objective c^T x (artificial columns forbidden from entering)
    tab[m][..width].fill(0.0);
    tab[m][..n].copy_from_slice(&prob.c[..n]);
    // Eliminate basic variables from reduced-cost row
    {
        let (rows, obj_part) = tab.split_at_mut(m);
        let obj_row = &mut obj_part[0];
        for (r, row) in rows.iter().enumerate() {
            let bcol = basis[r];
            let coeff = obj_row[bcol];
            if coeff.abs() > 1e-15 {
                for (oc, &rc) in obj_row.iter_mut().zip(row.iter()).take(width) {
                    *oc -= coeff * rc;
                }
            }
        }
    }

    total_pivots += simplex_loop(&mut tab, &mut basis, total_cols, &is_art, max_pivots)?;

    let mut x = vec![0.0f64; n];
    for r in 0..m {
        let bcol = basis[r];
        if bcol < n {
            x[bcol] = tab[r][total_cols].max(0.0);
        }
    }
    let objective: f64 = prob.c.iter().zip(&x).map(|(ci, xi)| ci * xi).sum();
    Ok(LpSolution {
        x,
        objective,
        pivots: total_pivots,
    })
}

fn simplex_loop(
    tab: &mut [Vec<f64>],
    basis: &mut [usize],
    total_cols: usize,
    forbidden: &[bool],
    max_pivots: usize,
) -> Result<usize, LpError> {
    let m = basis.len();
    let mut pivots = 0usize;
    let mut degenerate_streak = 0usize;
    let bland_threshold = (m * 2).max(32);

    loop {
        if pivots >= max_pivots {
            return Err(LpError::IterationLimit);
        }
        let use_bland = degenerate_streak >= bland_threshold;

        // Pricing: choose entering column with reduced cost < -EPS
        let mut enter = None;
        if use_bland {
            for c in 0..total_cols {
                if !forbidden.is_empty() && forbidden[c] {
                    continue;
                }
                if tab[m][c] < -EPS {
                    enter = Some(c);
                    break;
                }
            }
        } else {
            let mut best_rc = -EPS;
            for c in 0..total_cols {
                if !forbidden.is_empty() && forbidden[c] {
                    continue;
                }
                let rc = tab[m][c];
                if rc < best_rc {
                    best_rc = rc;
                    enter = Some(c);
                }
            }
        }
        let Some(enter_col) = enter else {
            return Ok(pivots);
        };

        // Ratio test: choose leaving row
        let mut leave: Option<usize> = None;
        let mut best_ratio = f64::INFINITY;
        let mut best_basic_col = usize::MAX;
        for r in 0..m {
            let a = tab[r][enter_col];
            if a > PIVOT_TOL {
                let rhs = tab[r][total_cols].max(0.0);
                let ratio = rhs / a;
                let better = if use_bland {
                    ratio < best_ratio - 1e-12
                        || ((ratio - best_ratio).abs() <= 1e-12 && basis[r] < best_basic_col)
                } else {
                    // Break ties by larger pivot element for numerical stability
                    ratio < best_ratio - 1e-12
                        || ((ratio - best_ratio).abs() <= 1e-12
                            && leave.is_some_and(|lr| a > tab[lr][enter_col]))
                };
                if better {
                    best_ratio = ratio;
                    best_basic_col = basis[r];
                    leave = Some(r);
                }
            }
        }
        let Some(leave_row) = leave else {
            return Err(LpError::Unbounded);
        };

        if best_ratio < 1e-12 {
            degenerate_streak += 1;
        } else {
            degenerate_streak = 0;
        }

        pivot(tab, basis, leave_row, enter_col, total_cols);
        pivots += 1;
    }
}

fn pivot(tab: &mut [Vec<f64>], basis: &mut [usize], leave: usize, enter: usize, total_cols: usize) {
    let width = total_cols + 1;
    let piv = tab[leave][enter];
    let inv_piv = 1.0 / piv;

    // Normalize pivot row and collect non-zero columns for sparse elimination
    let mut nz_cols: Vec<(usize, f64)> = Vec::with_capacity(64);
    for (c, cell) in tab[leave].iter_mut().enumerate().take(width) {
        let v = *cell * inv_piv;
        if v.abs() > 1e-15 {
            *cell = v;
            nz_cols.push((c, v));
        } else {
            *cell = 0.0;
        }
    }
    tab[leave][enter] = 1.0;

    for (r, row_r) in tab.iter_mut().enumerate() {
        if r == leave {
            continue;
        }
        let factor = row_r[enter];
        if factor.abs() <= 1e-15 {
            continue;
        }
        for &(c, pv) in &nz_cols {
            row_r[c] -= factor * pv;
        }
        row_r[enter] = 0.0;
    }
    basis[leave] = enter;
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn solves_basic_minmax_lp() {
        // Minimize z s.t. x0 + x1 = 1, 2*x0 <= z, 3*x1 <= z => x0=0.6, x1=0.4, z=1.2
        let prob = LpProblem {
            num_vars: 3, // x0, x1, z
            c: vec![0.0, 0.0, 1.0],
            eq_rows: vec![(vec![(0, 1.0), (1, 1.0)], 1.0)],
            ub_rows: vec![
                (vec![(0, 2.0), (2, -1.0)], 0.0),
                (vec![(1, 3.0), (2, -1.0)], 0.0),
            ],
        };
        let sol = solve_lp(&prob).expect("LP should solve");
        assert!((sol.x[0] - 0.6).abs() < 1e-8);
        assert!((sol.x[1] - 0.4).abs() < 1e-8);
        assert!((sol.x[2] - 1.2).abs() < 1e-8);
    }

    #[test]
    fn solves_negative_rhs_ub_and_free_var() {
        // Minimize z = z_pos - z_neg s.t. x0 + x1 = 1, 2*x0 - z <= -5.0, 1*x1 - z <= -4.0
        // => z >= max(5 + 2*x0, 4 + x1); at x0=0, x1=1 -> max(5, 5) = 5.0
        let prob = LpProblem {
            num_vars: 4, // x0, x1, z_pos, z_neg
            c: vec![0.0, 0.0, 1.0, -1.0],
            eq_rows: vec![(vec![(0, 1.0), (1, 1.0)], 1.0)],
            ub_rows: vec![
                (vec![(0, 2.0), (2, -1.0), (3, 1.0)], -5.0),
                (vec![(1, 1.0), (2, -1.0), (3, 1.0)], -4.0),
            ],
        };
        let sol = solve_lp(&prob).expect("LP should solve");
        assert!((sol.objective - 5.0).abs() < 1e-8);
        assert!((sol.x[0] - 0.0).abs() < 1e-8);
        assert!((sol.x[1] - 1.0).abs() < 1e-8);
    }

    #[test]
    fn detects_infeasible() {
        let prob = LpProblem {
            num_vars: 1,
            c: vec![1.0],
            eq_rows: vec![(vec![(0, 1.0)], 2.0)],
            ub_rows: vec![(vec![(0, 1.0)], 1.0)],
        };
        assert_eq!(solve_lp(&prob).unwrap_err(), LpError::Infeasible);
    }
}
