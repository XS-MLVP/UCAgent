"""Register ToffeeUT workflows and application-wide UCAgent extensions."""

from pathlib import Path

import ucagent
from ucagent import Plugin

from ._distribution import REQUIRES_UCAGENT, __version__
from .checkers import (ToffeeUTAdoptionAssetChecker, ToffeeUTAdoptionHandoffChecker,
                       ToffeeUTAdoptionTaskChecker, ToffeeUTCandidateFixChecker,
                       ToffeeUTCaseReproductionChecker, ToffeeUTChecker, ToffeeUTCoverageBatchChecker,
                       ToffeeUTCoverageChecker, ToffeeUTDeliveryChecker, ToffeeUTEnvironmentChecker,
                       ToffeeUTExecutionBatchChecker, ToffeeUTExecutionChecker, ToffeeUTFollowupChecker, ToffeeUTLinkChecker,
                       ToffeeUTReviewFixChecker, ToffeeUTReviewIntakeChecker,
                       ToffeeUTReviewPublishChecker, ToffeeUTReviewReproduceChecker,
                       ToffeeUTSourceBatchChecker, ToffeeUTSpecificationChecker)
from .handoff import ToffeeUTHandoff
from .tools import RunToffee, create_tools
from .workflows import adopt, bug_review, fix, incremental, review, ut


def get_plugin():
    """Build the descriptor shared by manifest discovery and the installed entry point."""
    root = Path(__file__).resolve().parent
    # The bundled copy ships with its exact host, including untagged development wheels.
    bundled = Path(ucagent.__file__).resolve().parent / "applications/ToffeeUT/src/toffee_ut"
    host_requirement = REQUIRES_UCAGENT
    if not ucagent.SOURCE_TREE_RUNTIME and root == bundled:
        host_requirement = f"=={ucagent.__version__}"
    return Plugin(
        name="toffee-ut", version=__version__, root=root,
        requires_ucagent=host_requirement,
        # Reader alternatives are checked per capture, not as cumulative startup requirements.
        python_requirements=("uc-toffee[runner]>=2.5.0,<3", "PyYAML>=6,<7", "Jinja2>=3.1.6,<4", "markdown-it-py>=3,<5"),
        description="Toffee 2 UT projects with document-aware preparation and deterministic automation",
        workflows=(ut.get_workflow(root), review.get_workflow(root), fix.get_workflow(root),
                   adopt.get_workflow(root), bug_review.get_workflow(root),
                   incremental.get_workflow(root)),
        tool_factories=(create_tools,), manager_tools=(RunToffee,),
        runtime_hooks=(ToffeeUTHandoff,),
        checkers=(ToffeeUTChecker, ToffeeUTLinkChecker, ToffeeUTSourceBatchChecker, ToffeeUTCoverageBatchChecker,
                  ToffeeUTExecutionBatchChecker, ToffeeUTSpecificationChecker,
                  ToffeeUTEnvironmentChecker, ToffeeUTCoverageChecker, ToffeeUTExecutionChecker,
                  ToffeeUTDeliveryChecker, ToffeeUTAdoptionTaskChecker, ToffeeUTAdoptionAssetChecker,
                  ToffeeUTAdoptionHandoffChecker, ToffeeUTReviewIntakeChecker, ToffeeUTReviewReproduceChecker,
                  ToffeeUTReviewFixChecker, ToffeeUTReviewPublishChecker, ToffeeUTCaseReproductionChecker,
                  ToffeeUTCandidateFixChecker, ToffeeUTFollowupChecker),
    )
