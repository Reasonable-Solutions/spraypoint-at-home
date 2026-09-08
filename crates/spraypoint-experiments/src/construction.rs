//! Compact construction evidence without archiving a FIB per treatment.
use crate::*;

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Success {
    pub forwarding_digest: String,
    pub levels: Vec<core::DestinationLevels>,
    pub warnings: Vec<String>,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Summary {
    pub version: u32,
    pub calculation: Result<Success, core::CalculationError>,
    pub strict: Result<Success, core::CalculationError>,
    pub strict_matches: Option<bool>,
}
pub fn summarize(case: &Case) -> Result<Summary, String> {
    let mut case = case.clone();
    normalize_case(&mut case)?;
    if !case.failures.is_empty() {
        return Err("materialize physical failures before construction summary".into());
    }
    let calc = calculate(&case, &case.graph);
    let mut strict_case = case.clone();
    strict_case.policy = core::ConstructionPolicy::Strict;
    let strict = calculate(&strict_case, &strict_case.graph);
    let strict_matches = match (&calc, &strict) {
        (Ok(a), Ok(b)) => {
            if a.forwarding != b.forwarding {
                return Err("strict/bounded forwarding disagreement".into());
            }
            Some(true)
        }
        _ => None,
    };
    let compact = |r: Result<core::Calculation,core::CalculationError>| -> Result<Result<Success,core::CalculationError>,String> {
        Ok(match r {
            Ok(c) => Ok(Success {forwarding_digest:core::digest("experiment-fib-v1",&c.forwarding).map_err(|e|e.to_string())?,levels:c.levels,warnings:c.warnings}),
            Err(e) => Err(e),
        })
    };
    Ok(Summary {
        version: 1,
        calculation: compact(calc)?,
        strict: compact(strict)?,
        strict_matches,
    })
}
