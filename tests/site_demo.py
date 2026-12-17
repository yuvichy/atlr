"""A realistic synthetic dataset for the site: 25 professors (CS, quantum, neuro), programs and
coverage. Names are invented and every URL is on example.edu.

``uv run python tests/site_demo.py OUT_DIR [SCREENSHOT_DIR]`` writes a double-clickable demo site
into OUT_DIR and, when SCREENSHOT_DIR is given, Faculty / Programs / Coverage screenshots.
"""

import hashlib
import sys
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from atelier.models import (
    Coverage,
    DeadlineKind,
    LabProfile,
    Opportunity,
    OppType,
    Status,
    make_opportunity,
)
from atelier.site import write_site

TODAY = date(2026, 12, 17)
NOW = datetime(2026, 12, 17, 9, 30, tzinfo=UTC)


def _slug(name: str) -> str:
    return name.lower().replace(" ", "-").replace("'", "")


def lab_profile(name: str, summary: str, tags: tuple[str, ...], **kw: Any) -> LabProfile:
    host = f"https://{_slug(name).split('-')[-1]}lab.example.edu"
    values: dict[str, Any] = {
        "lab_url": host,
        "summary": summary,
        "own_words": None,
        "own_words_url": None,
        "tags": tags,
        "undergrad_quote": None,
        "undergrad_quote_url": None,
        "undergrad_policy": "not_mentioned",
        "strict_rule_quote": None,
        "strict_rule_url": None,
        "checked": date(2026, 12, 2),
        "email": f"{_slug(name).split('-')[-1]}@example.edu",
    }
    values.update(kw)
    return LabProfile(**values)


def person(
    name: str,
    dept: str,
    score: float,
    *,
    works: tuple[str, ...] = (),
    departments: tuple[str, ...] | None = None,
    profile: LabProfile | None = None,
    maybe: bool = False,
    in_directory: bool = True,
    fields: tuple[str, ...] = (),
    new: bool = False,
) -> Opportunity:
    contact = f"https://{dept}.example.edu/people/{_slug(name)}"
    sources = (
        (contact,)
        if in_directory
        else (f"https://openalex.org/A{int(hashlib.sha256(name.encode()).hexdigest()[:8], 16)}",)
    )
    base = make_opportunity(
        type=OppType.LAB,
        title=name,
        today=TODAY,
        contact_name=name,
        contact_url=contact if in_directory else None,
        source_urls=sources,
        recent_works=works,
        fields=fields,
        origin="directory" if in_directory else "openalex",
    )
    why = "No match with your interests" if score <= 0.1 else "Matches your interests"
    return replace(
        base,
        score=score,
        maybe=maybe,
        why_match="Mostly outside your interests" if maybe else why,
        departments=departments if departments is not None else (dept.upper(),),
        profile=profile,
        in_directory=in_directory,
        new=new,
    )


def demo_faculty() -> list[Opportunity]:
    cs = ("Computer Science",)
    pme_cqe = ("Pritzker School of Molecular Engineering", "Chicago Quantum Exchange (Argonne)")
    return [
        person(
            "Madoc Okafor",
            "cs",
            0.98,
            departments=cs + ("Data Science Institute",),
            works=("Certified robustness for transformers", "Margins and generalization"),
            profile=lab_profile(
                "Madoc Okafor",
                "The lab studies why deep networks generalize and how to make them robust to "
                "adversarial inputs. Recent work proves guarantees for transformer models.",
                ("machine learning", "robustness", "Learning Theory"),
                own_words="We want learning systems whose behaviour we can actually prove things "
                "about.",
                own_words_url="https://okaforlab.example.edu/about",
                undergrad_quote="We regularly host undergraduate researchers during the academic "
                "year.",
                undergrad_quote_url="https://okaforlab.example.edu/join",
                undergrad_policy="welcomes",
            ),
            new=True,
        ),
        person(
            "Dyfan Reyes-Hart",
            "cs",
            0.93,
            departments=cs,
            works=("Small language models that reason", "Evaluating chain-of-thought"),
            profile=lab_profile(
                "Dyfan Reyes-Hart",
                "Builds and evaluates language models that reason step by step. The group also "
                "studies how people use AI writing tools.",
                ("natural language processing", "Language Models"),
                own_words="Language is the interface; reasoning is the hard part.",
                own_words_url="https://hachaeslaennlab.example.edu/",
                strict_rule_quote="Applicants must be juniors or above and have completed CMSC "
                "27200.",
                strict_rule_url="https://hachaeslaennlab.example.edu/join",
            ),
        ),
        person(
            "Priya Venkataraman",
            "cs",
            0.86,
            departments=cs,
            works=("Compilers for sparse tensor programs",),
            profile=lab_profile(
                "Priya Venkataraman",
                "Designs compilers and runtimes that make machine-learning workloads fast on "
                "new hardware, e.g. sparse accelerators. Students build real systems.",
                ("systems", "compilers", "machine learning"),
            ),
        ),
        person(
            "Tancred Wierzbicki",
            "cs",
            0.72,
            departments=cs,
            works=("Designing explanations people trust", "Interactive model debugging"),
            fields=("human-computer interaction", "machine learning"),
        ),
        person(
            "Lena Fischbach",
            "cs",
            0.66,
            departments=cs,
            works=("Verified neural network inference",),
            profile=lab_profile(
                "Lena Fischbach",
                "Uses formal verification to check that neural-network software does what it "
                "claims.",
                ("programming languages", "verification"),
                undergrad_quote="Our lab does not take undergraduate researchers at this time.",
                undergrad_quote_url="https://fischbachlab.example.edu/people",
                undergrad_policy="no",
            ),
        ),
        person(
            "Kwame Asante",
            "cs",
            0.1,
            departments=cs,
            works=("Lattice-based signatures",),
            fields=("cryptography",),
            profile=lab_profile(
                "Kwame Asante",
                "Designs post-quantum signature schemes from lattices.",
                ("cryptography",),
            ),
        ),
        person(
            "Saffi Marchetti",
            "dsi",
            0.81,
            departments=("Data Science Institute", "Statistics"),
            works=("Causal discovery from messy data",),
            profile=lab_profile(
                "Saffi Marchetti",
                "Develops methods to learn cause and effect from observational data, with "
                "applications in health and policy.",
                ("causal inference", "Statistics", "machine learning"),
                own_words="Correlation is cheap. We go after the why.",
                own_words_url="https://marchettilab.example.edu/research",
            ),
        ),
        person(
            "Halvard Tanabe",
            "cs",
            0.58,
            departments=(),
            works=("Learning dexterous manipulation from video", "Sim-to-real transfer"),
            in_directory=False,
            fields=("robotics", "machine learning"),
        ),
        person("Gerlinde Nair", "cs", 0.1, departments=cs, works=("Radiance fields at scale",)),
        person(
            "Azra Lindqvist",
            "pme",
            0.95,
            departments=pme_cqe,
            works=("Bosonic codes below threshold", "Erasure qubits"),
            profile=lab_profile(
                "Azra Lindqvist",
                "Invents quantum error-correcting codes and tests them on real hardware. The "
                "goal is a logical qubit that outlives its parts.",
                ("Quantum", "error correction", "quantum computing"),
                own_words="Noise is the enemy; clever encoding is the weapon.",
                own_words_url="https://lindqvistlab.example.edu/",
                undergrad_quote="Undergraduates interested in quantum hardware should email Azra "
                "with a CV.",
                undergrad_quote_url="https://lindqvistlab.example.edu/join",
                undergrad_policy="welcomes",
            ),
            new=True,
        ),
        person(
            "Rainier Ortega",
            "pme",
            0.9,
            departments=("Pritzker School of Molecular Engineering",),
            works=("Fluxonium qubits with millisecond coherence",),
            profile=lab_profile(
                "Rainier Ortega",
                "Builds superconducting qubits and the microwave electronics that control them.",
                ("quantum", "superconducting qubits"),
            ),
        ),
        person(
            "Nadia Haddad",
            "physics",
            0.77,
            departments=("Physics",),
            works=("Diamond NV magnetometry of neurons",),
            profile=lab_profile(
                "Nadia Haddad",
                "Uses defects in diamond as tiny quantum sensors, including for signals in "
                "living cells.",
                ("quantum sensing", "Quantum"),
            ),
        ),
        person(
            "Benedikt Kraus",
            "cs",
            0.88,
            departments=("Computer Science", "Chicago Quantum Exchange"),
            works=("Quantum algorithms for linear systems, revisited",),
            fields=("quantum computing", "algorithms"),
        ),
        person(
            "Yuki Morimoto",
            "cqe",
            0.62,
            departments=("Chicago Quantum Exchange (Argonne)",),
            works=("Entanglement distribution over metro fiber",),
            profile=lab_profile(
                "Yuki Morimoto",
                "Builds quantum networks that link labs across the Chicago area with fiber.",
                ("quantum networks", "quantum"),
            ),
        ),
        person(
            "Olumide Bankhurst",
            "physics",
            0.1,
            departments=("Physics",),
            works=("Spin ice",),
            profile=lab_profile(
                "Olumide Bankhurst", "Studies frustrated magnets such as spin ice.", ("magnetism",)
            ),
        ),
        person(
            "Clara Jensen",
            "physics",
            0.05,
            maybe=True,
            departments=("Physics",),
            works=("Ultracold molecule collisions",),
        ),
        person(
            "Ivan Petrov",
            "pme",
            0.68,
            departments=(),
            works=("Two-dimensional magnets for qubits",),
            in_directory=False,
            profile=lab_profile(
                "Ivan Petrov",
                "Grows new quantum materials and measures how electrons behave in them.",
                ("quantum materials",),
            ),
        ),
        person(
            "Edric Sorensen",
            "neuro",
            0.96,
            departments=("Neurobiology", "Committee on Computational Neuroscience"),
            works=("Recurrent networks that learn like cortex", "Dopamine and prediction"),
            profile=lab_profile(
                "Edric Sorensen",
                "Builds computational models of how the brain learns from reward, tested against "
                "recordings from mice. Students write models and analyse data.",
                ("computational neuroscience", "Deep Learning", "reinforcement learning"),
                own_words="We use machine learning to ask how brains learn, and brains to ask "
                "how machines should.",
                own_words_url="https://sofaetrahandlab.example.edu/",
                undergrad_quote="Undergraduates with coding experience are encouraged to reach "
                "out.",
                undergrad_quote_url="https://sofaetrahandlab.example.edu/join",
                undergrad_policy="welcomes",
            ),
        ),
        person(
            "Merewyn Bell",
            "neuro",
            0.84,
            departments=("Neurobiology",),
            works=("Circuit dynamics in motor cortex",),
            profile=lab_profile(
                "Merewyn Bell",
                "Records from large populations of neurons to understand how circuits produce "
                "movement.",
                ("systems neuroscience", "neural circuits"),
            ),
        ),
        person(
            "Aisha Ravensby",
            "psych",
            0.74,
            departments=("Psychology",),
            works=("How children learn word meanings",),
            profile=lab_profile(
                "Aisha Ravensby",
                "Studies how people learn language, comparing children with language models.",
                ("cognitive science", "language", "language models"),
            ),
        ),
        person(
            "Jorund Whitfield",
            "neuro",
            0.89,
            departments=("Neuroscience Institute",),
            works=("Neural codes for uncertainty", "Bayesian decoders of population activity"),
            fields=("computational neuroscience", "machine learning"),
        ),
        person(
            "Marisol Suzuki",
            "dsi",
            0.79,
            departments=("Data Science Institute", "Neuroscience Institute"),
            works=("Example continual learning",),
            profile=lab_profile(
                "Marisol Suzuki",
                "Borrows ideas from neuroscience to build AI that keeps learning without "
                "forgetting.",
                ("deep learning", "neuro-AI", "continual learning"),
            ),
        ),
        person(
            "Gerald Adeyemi",
            "neuro",
            0.05,
            maybe=True,
            departments=("Neurobiology",),
            works=("Synaptic vesicle proteins",),
        ),
        person(
            "Beatrix Holm",
            "philosophy",
            0.7,
            departments=("Philosophy",),
            works=("What would it take for an AI to understand?",),
            profile=lab_profile(
                "Beatrix Holm",
                "A philosopher working on understanding, meaning and the minds of AI systems.",
                ("philosophy of AI", "language models"),
                lab_url=None,
            ),
        ),
        person(
            "Theo Navarette",
            "neuro",
            0.1,
            departments=("Neurobiology",),
            works=("Gait",),
            profile=lab_profile(
                "Theo Navarette", "Records spinal circuits that pattern walking.", ("locomotion",)
            ),
        ),
        # Gerlinde Nair is not profiled yet: her research match is unknown, so the default view
        # keeps her, in a group of her own below the matches.
    ]


def program(title: str, kind: OppType, **kw: Any) -> Opportunity:
    changes = {k: kw.pop(k) for k in ("score", "maybe", "status", "new", "stale") if k in kw}
    base = make_opportunity(
        type=kind,
        title=title,
        today=TODAY,
        source_urls=(f"https://college.example.edu/{_slug(title)}",),
        **kw,
    )
    return replace(base, why_match="Matches your interests", **changes)


def demo_programs() -> list[Opportunity]:
    return [
        program(
            "Commons Undergraduate Research Scholars",
            OppType.FUNDING,
            deadline=date(2027, 2, 1),
            deadline_kind=DeadlineKind.REAL,
            paid=True,
            score=0.5,
        ),
        program(
            "Summer Undergraduate Research in Quantum",
            OppType.POSITION,
            deadline=date(2027, 1, 20),
            deadline_kind=DeadlineKind.REAL,
            fields=("quantum computing",),
            paid=True,
            score=0.9,
            new=True,
        ),
        program(
            "Argonne summer internship",
            OppType.POSITION,
            deadline=date(2027, 1, 31),
            deadline_kind=DeadlineKind.PLACEHOLDER,
            restrictions=("US citizens or permanent residents",),
            term="Summer 2027",
            score=0.7,
        ),
        program(
            "Quantum hackathon",
            OppType.EVENT,
            deadline=date(2027, 1, 23),
            deadline_kind=DeadlineKind.REAL,
            score=0.8,
        ),
        program(
            "Neuroscience seminar: dendritic computation",
            OppType.EVENT,
            deadline_kind=DeadlineKind.UNCONFIRMED,
            score=0.6,
        ),
        program(
            "Data science clinic research assistant",
            OppType.POSITION,
            deadline=date(2027, 3, 1),
            deadline_kind=DeadlineKind.UNCONFIRMED,
            evidence_quote="Applications reviewed on a rolling basis starting in March.",
            score=0.6,
            stale=True,
        ),
        program(
            "Autumn research grant",
            OppType.FUNDING,
            deadline=date(2026, 10, 15),
            deadline_kind=DeadlineKind.REAL,
            status=Status.PAST,
        ),
    ]


def demo_coverage() -> list[Coverage]:
    def unit(name: str, status: Any, people: int, note: str = "") -> Coverage:
        return Coverage(name, f"https://{_slug(name)}.example.edu/people", status, people, note)

    return [
        unit("Computer Science", "ok", 62),
        unit("Data Science Institute", "ok", 41),
        unit("Statistics", "ok", 38),
        unit("Pritzker School of Molecular Engineering", "ok", 55),
        unit("Chicago Quantum Exchange", "ok", 120),
        unit("Physics", "ok", 70),
        unit("Mathematics", "empty", 0, "page loaded but listed no people"),
        unit("Neurobiology", "ok", 44),
        unit("Neuroscience Institute", "failed", 0, "HTTP 503 Service Unavailable"),
        unit("Psychology", "ok", 50),
        unit("Committee on Computational Neuroscience", "ok", 18),
        unit("Philosophy", "ok", 30),
        unit("TTIC", "ok", 35),
        unit("Fermilab", "skipped", 0, "only scientists with UChicago appointments"),
    ]


def write_demo(out_dir: Path) -> Path:
    return write_site(
        demo_faculty() + demo_programs(),
        coverage=demo_coverage(),
        failed=["neuroscience-institute.example.edu: HTTP 503"],
        needs_check=[("Research opportunities board", "https://jobs.example.edu/research")],
        warnings=[],
        out_dir=out_dir,
        now=NOW,
    )


def screenshots(index: Path, shots: Path) -> None:  # pragma: no cover - manual helper
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, chromium_sandbox=True)
        page = browser.new_page(viewport={"width": 1280, "height": 860})
        page.goto(index.as_uri())
        page.keyboard.press("Enter")  # expand the top row
        page.screenshot(path=str(shots / "site-faculty.png"))
        page.keyboard.press("3")
        page.keyboard.press("ArrowDown")
        page.screenshot(path=str(shots / "site-programs.png"))
        page.evaluate("location.hash = '#coverage'")
        page.screenshot(path=str(shots / "site-coverage.png"))
        browser.close()


if __name__ == "__main__":  # pragma: no cover - manual helper
    index = write_demo(Path(sys.argv[1]))
    print(index)
    if len(sys.argv) > 2:
        screenshots(index, Path(sys.argv[2]))
