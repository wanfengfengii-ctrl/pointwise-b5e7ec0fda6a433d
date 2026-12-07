class PhasePairConflict(ValueError):
    pass


class PhasePairNotFound(LookupError):
    pass


class PhaseSampleNotFound(LookupError):
    pass


class PhaseBindingConflict(ValueError):
    pass


class ModelEvidenceConflict(ValueError):
    pass


class PhaseEvidenceUnavailable(LookupError):
    pass
