"""Expose Checker adapters on demand so offline audits can use the rules independently."""

from importlib import import_module


_ADAPTER_MODULES = {
    'ToffeeUTAdoptionAssetChecker': 'adoption',
    'ToffeeUTAdoptionChecker': 'adoption',
    'ToffeeUTAdoptionHandoffChecker': 'adoption',
    'ToffeeUTAdoptionTaskChecker': 'adoption',
    'ToffeeUTBatchChecker': 'phases',
    'ToffeeUTCandidateFixChecker': 'case_publication',
    'ToffeeUTCasePublicationChecker': 'case_publication',
    'ToffeeUTCaseReproductionChecker': 'case_publication',
    'ToffeeUTChecker': 'phases',
    'ToffeeUTCoverageBatchChecker': 'phases',
    'ToffeeUTCoverageChecker': 'phases',
    'ToffeeUTDeliveryChecker': 'phases',
    'ToffeeUTEnvironmentChecker': 'phases',
    'ToffeeUTExecutionBatchChecker': 'phases',
    'ToffeeUTExecutionChecker': 'phases',
    'ToffeeUTFollowupChecker': 'case_publication',
    'ToffeeUTLinkChecker': 'link',
    'ToffeeUTReviewChecker': 'review',
    'ToffeeUTReviewFixChecker': 'review',
    'ToffeeUTReviewIntakeChecker': 'review',
    'ToffeeUTReviewPublishChecker': 'review',
    'ToffeeUTReviewReproduceChecker': 'review',
    'ToffeeUTSourceBatchChecker': 'phases',
    'ToffeeUTSpecificationChecker': 'phases',
}
__all__ = list(_ADAPTER_MODULES)


def __getattr__(name):
    """Resolve a public Checker to its defining class when a plugin consumer requests it."""
    if name not in _ADAPTER_MODULES:
        raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
    cls = getattr(import_module(f'.{_ADAPTER_MODULES[name]}', __name__), name)
    globals()[name] = cls
    return cls


def __dir__():
    """Include public adapter names when inspecting the package before plugin registration."""
    return sorted(set(globals()) | set(__all__))
