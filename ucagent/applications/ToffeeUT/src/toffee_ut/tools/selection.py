"""Assemble the tool set for one ToffeeUT mission."""


def create_tools(context):
    """Build task-bound tools without importing review workflows before they are selected."""
    from .ut_batch_write import UTBatchWrite
    from .build_toffee_dut import BuildToffeeDUT
    from .coverage_info import CoverageInfo
    from .ut_project import UTProject
    from .wave_diff import WaveDiff
    from .wave_info import WaveInfo
    from ..waveforms.readers import configured_readers

    configured_readers(context.cfg)
    values = dict(workspace=str(context.workspace), project=context.output_dir, dut=context.dut_name, cfg=context.cfg)
    if context.cfg.get_value('runtime_options.ut_review_standalone', False):
        from .review_ut_case import ReviewUTCase
        return [ReviewUTCase(**values)]
    if context.cfg.get_value('runtime_options.ut_review_session', False):
        from .review_case import ReviewCase
        return [ReviewCase(workspace=str(context.workspace), cfg=context.cfg)]
    wave = WaveInfo(**values)
    tools = [UTProject(**values, observations=wave.observations), BuildToffeeDUT(**values), wave, WaveDiff(**values),
             CoverageInfo(**values), UTBatchWrite(**values)]
    if context.cfg.get_value('runtime_options.ut_case_followup', 'none') != 'none':
        from .review_ut_case import ReviewUTCase
        tools.append(ReviewUTCase(**values))
    return tools
