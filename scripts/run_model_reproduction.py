#!/usr/bin/env python
"""Reproduce a published SBML model run under a declared numerical protocol (#206).

NosoVolution lighthouse 2. Loads a public SBML model with RoadRunner, executes
the SED-ML time course (reconstructing and labeling one when the archive
publishes none), compares a tight-tolerance reference with a loose run, attempts
a second (explicit RK4) configuration, and runs an altered-initial-condition
negative control. A contract is registered before any run and the verdict is
derived mechanically.

Example::

    python scripts/run_model_reproduction.py --sbml model.xml \
        --source-url https://www.ebi.ac.uk/biomodels/BIOMD0000000005
"""

from __future__ import annotations

import argparse
import json
import math
import platform
from dataclasses import asdict
from pathlib import Path
from typing import Any, Sequence

from med_research.biomed.model_reproduction import (
    TimeCourse,
    compare_trajectories,
    hash_file,
    parse_sedml_time_course,
)
from med_research.biomed.research_contract import (
    Baseline,
    ClaimsLedger,
    Controls,
    HypothesisContract,
    MetricSpec,
    Prediction,
    artifact_ref,
    pre_register,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_DIR = REPO_ROOT / "data" / "reports" / "research"


def _portable_path(path: Path) -> Path:
    try:
        return path.resolve().relative_to(REPO_ROOT)
    except ValueError:
        return path.resolve()


def _load_roadrunner():
    try:
        import roadrunner
    except ImportError as exc:  # pragma: no cover - optional research dependency
        raise SystemExit("libroadrunner is not installed; run: pip install libroadrunner") from exc
    return roadrunner


def _write_reconstructed_sedml(path: Path, model_file: str, course: TimeCourse) -> None:
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<sedML xmlns="http://sed-ml.org/sed-ml/level1/version4" level="1" version="4">
  <listOfModels>
    <model id="model1" language="urn:sedml:language:sbml" source="{model_file}"/>
  </listOfModels>
  <listOfSimulations>
    <uniformTimeCourse id="sim1" initialTime="{course.initial_time}"
        outputStartTime="{course.output_start_time if course.output_start_time is not None else course.initial_time}"
        outputEndTime="{course.end_time}" numberOfPoints="{course.number_of_points}">
      <algorithm kisaoID="KISAO:0000019"/>
    </uniformTimeCourse>
  </listOfSimulations>
</sedML>
"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(xml, encoding="utf-8", newline="\n")


def build_contract(
    *,
    model_id: str,
    model_hash: str,
    source_url: str,
    course: TimeCourse,
    sedml_provenance: str,
) -> HypothesisContract:
    return HypothesisContract(
        title=f"Numerical reproduction of {model_id}",
        question=(
            "Does an independently configured RoadRunner run reproduce the model's "
            "tight-tolerance reference trajectory within declared tolerances, with a "
            "detectable negative control?"
        ),
        rationale=(
            "A solver that merely exits successfully proves nothing. A reference trajectory, "
            "an explicit tolerance, a second configuration and a deliberately altered run "
            "separate numerical validity from biological validity."
        ),
        data_sources=[
            f"{model_id} from BioModels ({source_url})",
            f"SBML sha256:{model_hash}",
            (
                f"SED-ML time course initial={course.initial_time} end={course.end_time} "
                f"points={course.number_of_points} ({sedml_provenance})"
            ),
            "RoadRunner engine (version recorded in the artifact)",
        ],
        predictions=[
            Prediction(
                statement="Loose CVODE stays within 1% of the tight reference",
                metric="solver_max_rel_difference",
                direction="at_most",
                threshold=0.01,
            ),
            Prediction(
                statement="The altered-initial-condition control is detected",
                metric="negative_control_max_abs_difference",
                direction="at_least",
                threshold=1.0,
            ),
            Prediction(
                statement="The reference trajectory is entirely finite",
                metric="reference_finite_fraction",
                direction="at_least",
                threshold=1.0,
            ),
        ],
        baseline=Baseline(
            name="manual default run",
            description="RoadRunner defaults with no declared tolerance or comparison.",
        ),
        metrics=[
            MetricSpec(
                name="solver_max_rel_difference",
                definition="Max relative difference between tight and loose CVODE runs.",
            ),
            MetricSpec(
                name="negative_control_max_abs_difference",
                definition="Max absolute difference between reference and altered-init run.",
            ),
            MetricSpec(
                name="reference_finite_fraction",
                definition="1.0 when every reference value is finite, else 0.0.",
            ),
        ],
        controls=Controls(
            positive="The reference is the tight-tolerance CVODE trajectory of the same model.",
            negative="One species' initial concentration is scaled by 1.5 before the control run.",
            confounders=[
                "the published figure was not digitized, so the reference is a tight numerical solution",
                "SED-ML is reconstructed when the archive publishes none",
                "solver agreement is numerical validity, not biological validity",
            ],
        ),
        analysis_plan=(
            "Load the SBML, run CVODE at tight tolerances as the reference, repeat at loose "
            "tolerances and with RK4, then run the altered-initial-condition control. Compare "
            "on the SED-ML time grid with atol + rtol * |reference|."
        ),
    )


def _finite_fraction(trajectory: Sequence[Sequence[float]]) -> float:
    values = [value for row in trajectory for value in row]
    if not values:
        return 0.0
    return round(sum(1 for value in values if math.isfinite(value)) / len(values), 4)


def run(args: argparse.Namespace) -> dict[str, Any]:
    roadrunner = _load_roadrunner()
    sbml = args.sbml
    if not sbml.is_file():
        raise SystemExit(f"SBML file not found: {sbml}")

    if args.sedml:
        course = parse_sedml_time_course(args.sedml)
        sedml_path = args.sedml
        sedml_provenance = "published SED-ML"
    else:
        course = TimeCourse(
            initial_time=args.start,
            end_time=args.end,
            number_of_points=args.points,
            output_start_time=args.start,
        )
        sedml_path = None
        sedml_provenance = "reconstructed (archive publishes no SED-ML)"

    model_hash = hash_file(sbml)
    contract = build_contract(
        model_id=sbml.stem,
        model_hash=model_hash,
        source_url=args.source_url,
        course=course,
        sedml_provenance=sedml_provenance,
    )
    contract_path = pre_register(contract, args.output_dir / "contracts")

    if sedml_path is None:
        sedml_path = args.output_dir / f"{contract.contract_id}_reconstructed.sedml"
        _write_reconstructed_sedml(sedml_path, sbml.name, course)

    rr = roadrunner.RoadRunner(str(sbml))
    species_ids = list(rr.model.getFloatingSpeciesIds())
    reaction_ids = list(rr.model.getReactionIds())
    moiety_ids = list(rr.model.getConservedMoietyIds())

    def simulate(rtol: float, atol: float) -> list[list[float]]:
        rr.integrator = "cvode"
        rr.integrator.relative_tolerance = rtol
        rr.integrator.absolute_tolerance = atol
        rr.resetToOrigin()
        data = rr.simulate(course.initial_time, course.end_time, course.points)
        return [[float(value) for value in row] for row in data]

    reference = simulate(1e-10, 1e-12)
    loose = simulate(1e-6, 1e-9)

    rk4: list[list[float]] = []
    rk4_error = ""
    try:
        rr.integrator = "rk4"
        rr.integrator.step_size = args.rk4_step
        rr.resetToOrigin()
        data = rr.simulate(course.initial_time, course.end_time, course.points)
        rk4 = [[float(value) for value in row] for row in data]
    except (RuntimeError, ValueError, TypeError) as exc:
        rk4_error = f"{type(exc).__name__}: {exc}"

    rr.integrator = "cvode"
    rr.integrator.relative_tolerance = 1e-10
    rr.integrator.absolute_tolerance = 1e-12
    rr.resetToOrigin()
    initial = list(rr.model.getFloatingSpeciesInitConcentrations())
    rr.model.setFloatingSpeciesInitConcentrations(
        [float(value) * args.negative_scale for value in initial]
    )
    rr.reset()
    altered = [
        [float(value) for value in row]
        for row in rr.simulate(course.initial_time, course.end_time, course.points)
    ]

    solver_comparison = compare_trajectories(reference, loose, rtol=args.rtol, atol=args.atol)
    control_comparison = compare_trajectories(reference, altered, rtol=args.rtol, atol=args.atol)
    rk4_comparison = (
        compare_trajectories(reference, rk4, rtol=args.rtol, atol=args.atol).to_dict()
        if rk4
        else {"attempted": True, "error": rk4_error or "no output"}
    )

    observed = {
        "solver_max_rel_difference": round(solver_comparison.max_rel_difference, 6),
        "negative_control_max_abs_difference": round(control_comparison.max_abs_difference, 6),
        "reference_finite_fraction": _finite_fraction(reference),
    }

    results_path = args.output_dir / f"model_reproduction_{contract.contract_id}.json"
    payload = {
        "contract_id": contract.contract_id,
        "contract_hash": contract.content_hash,
        "model": {
            "id": rr.getModelId(),
            "name": rr.getModelName(),
            "species": species_ids,
            "reactions": reaction_ids,
            "conserved_moieties": moiety_ids,
            "sbml": {
                "path": str(_portable_path(sbml)),
                "sha256": model_hash,
                "source_url": args.source_url,
            },
        },
        "sedml": {
            "path": str(_portable_path(sedml_path)),
            "sha256": hash_file(sedml_path),
            "provenance": sedml_provenance,
            "time_course": asdict(course),
        },
        "engine": {
            "name": "libroadrunner",
            "version": getattr(roadrunner, "__version__", "unknown"),
            "python": platform.python_version(),
            "platform": platform.platform(),
        },
        "runs": {
            "reference": {"integrator": "cvode", "rtol": 1e-10, "atol": 1e-12},
            "loose": {"integrator": "cvode", "rtol": 1e-6, "atol": 1e-9},
            "solver_comparison": solver_comparison.to_dict(),
            "rk4": {"step_size": args.rk4_step, **rk4_comparison},
            "negative_control": {
                "scale": args.negative_scale,
                **control_comparison.to_dict(),
            },
        },
        "observed": observed,
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    results_path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )

    record = ClaimsLedger(args.output_dir / "claims_ledger.jsonl").append(
        contract,
        observed=observed,
        summary=(
            f"Model reproduction {payload['model']['id']}: tight-vs-loose max rel diff "
            f"{observed['solver_max_rel_difference']:.2e}, altered-init control max abs diff "
            f"{observed['negative_control_max_abs_difference']:.3f}, reference finite "
            f"{observed['reference_finite_fraction']:.2f}."
        ),
        artifacts=[artifact_ref(_portable_path(results_path), "model reproduction bundle")],
        limitations=[
            "The published figure was not digitized; the reference is a tight numerical solution.",
            "SED-ML was reconstructed when the archive publishes none.",
            "Numerical agreement does not establish biological validity.",
            "RK4 is explicit and may be unstable on a stiff model; non-finite output is a numerical finding, not a biological contradiction.",
        ],
    )

    return {
        "contract": {
            "id": contract.contract_id,
            "path": str(contract_path),
            "hash": contract.content_hash,
        },
        "model": payload["model"],
        "sedml": payload["sedml"],
        "engine": payload["engine"],
        "observed": observed,
        "rk4": payload["runs"]["rk4"],
        "claim": {"status": record.status, "summary": record.summary},
        "results_path": str(results_path),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sbml", type=Path, required=True)
    parser.add_argument("--sedml", type=Path)
    parser.add_argument("--source-url", default="")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--start", type=float, default=0.0)
    parser.add_argument("--end", type=float, default=100.0)
    parser.add_argument("--points", type=int, default=101)
    parser.add_argument("--rtol", type=float, default=1e-3)
    parser.add_argument("--atol", type=float, default=1e-6)
    parser.add_argument("--rk4-step", type=float, default=0.01)
    parser.add_argument("--negative-scale", type=float, default=1.5)
    args = parser.parse_args(argv)
    print(json.dumps(run(args), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
