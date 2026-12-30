"""Recheck explicit reviewer observations against a signed native trace."""
from rca.run_records import reference as run_reference
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from rca.run_records import archived_run

from .wave_context import decode_wave_context, signed_wave_context

Name = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]
Digest = Annotated[str, StringConstraints(pattern=r'^[0-9a-f]{64}$')]


class SampleSite(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    cycle: int = Field(ge=0)
    phase: Literal['before', 'settled']
    pin: Name


class Sample(SampleSite):
    value: int = Field(ge=0)


class RequiredSite(SampleSite):
    node: Name


class Observation(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    node: Name
    signature: Digest
    wave_sha256: Digest
    clock: Name
    samples: list[Sample] = Field(min_length=1)

    @model_validator(mode='after')
    def unique(self):
        if len({(s.cycle, s.phase, s.pin) for s in self.samples}) != len(self.samples):
            raise ValueError('Duplicate pin at the same cycle and phase')
        return self


def compare_samples(context, observation):
    """A match only establishes a pin value, never its contractual meaning."""
    src = context.get('provenance', {})
    if (src.get('nodeid') != observation.node or src.get('run_signature') != observation.signature
            or context.get('wave_sha256') != observation.wave_sha256 or context.get('clock') != observation.clock):
        raise ValueError('Node, native signature, waveform or clock mismatch')
    rows = {r['cycle']: r for r in decode_wave_context(context)['rows']}
    results = []
    for sample in observation.samples:
        row = rows.get(sample.cycle)
        actual = row[sample.phase].get(sample.pin) if row else None
        if row is None:
            status = 'missing_cycle'
        elif sample.pin not in context['widths']:
            status = 'missing_pin'
        elif sample.value.bit_length() > context['widths'][sample.pin]:
            raise ValueError('Value wider than sampled pin')
        elif type(actual) is not int or actual < 0 or actual.bit_length() > context['widths'][sample.pin]:
            status = 'unknown'
        else:
            status = 'match' if actual == sample.value else 'conflict'
        results.append(dict(**sample.model_dump(), actual=actual, status=status,
                            time=row['time'] if row else None))
    states = {r['status'] for r in results}
    status = 'conflict' if 'conflict' in states else 'match' if states == {'match'} else 'incomplete'
    return dict(status=status, scope='sampled_values_only', signature=observation.signature,
                wave_sha256=observation.wave_sha256, node=observation.node, clock=observation.clock,
                samples=results)


def check_samples(workspace, project, dut, run_name, observation):
    run = archived_run(workspace, project, run_name)
    if run_reference(run['record']) != observation.signature or run['record']['dut'] != dut:
        raise ValueError('Unexpected signed run or DUT')
    context = signed_wave_context(workspace, project, dut, run, observation.node, clock=observation.clock)
    return compare_samples(context, observation)


def panel_samples(material, observations):
    """Check claims against packet contents. Authentication remains a separate step."""
    if not isinstance(observations, list) or not observations:
        raise ValueError('Expected nonempty observations')
    seen = set()
    results = []
    for item in observations:
        observation = Observation.model_validate(item)
        matches = [n for n in material.get('native', []) if n.get('node') == observation.node]
        if (len(matches) != 1 or observation.node in seen or not matches[0].get('clock_data')
                or material.get('run_signature') != observation.signature):
            raise ValueError('Missing, duplicate or mismatched native sample source')
        seen.add(observation.node)
        results.append(compare_samples(matches[0]['clock_data'], observation))
    return results


def missing_sites(required, results):
    """Require exact locations from the frozen packet, without supplying answers."""
    if not isinstance(required, list) or not required:
        raise ValueError('Expected nonempty required sample sites')
    sites = [RequiredSite.model_validate(x) for x in required]
    seen = {(r['node'], s['cycle'], s['phase'], s['pin']) for r in results for s in r['samples']}
    return [s.model_dump() for s in sites if (s.node, s.cycle, s.phase, s.pin) not in seen]


def bind_sites(material, required):
    """Freeze answer-free measurement sites only if present in this trace."""
    sites = missing_sites(required, [])
    native = {n['node']: n.get('clock_data') for n in material['native']}
    keys = set()
    for site in sites:
        ctx = native.get(site['node'])
        key = tuple(site.values())
        if (key in keys or not ctx or site['pin'] not in ctx['widths']
                or not ctx['start'] <= site['cycle'] < ctx['start'] + ctx['edges']):
            raise ValueError('Duplicate or unavailable sample site')
        keys.add(key)
    return dict(material, required_samples=sites)
