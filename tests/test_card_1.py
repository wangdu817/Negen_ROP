from dataclasses import asdict

import pytest

from rn_pre.analysis import extract_representative, integrate_nonuniform
from rn_pre.schemas import Axis, Case, ConditionValue, Dataset, Interval, Mechanism, RateData, Reaction, RepresentativeRule, Source, Species, StateData
from rn_pre.solvers import PSRConfig, default_gri30_h2_blend_sweep, default_gri30_temperature_sweep, solve_psr, solve_psr_sweep


def sample(axis, *, temperature=None):
    return Dataset(
        Source('test', 'sample'),
        Mechanism('sample', 'sample', [Species('OH', 'OH', {'O': 1, 'H': 1})], [Reaction('r', 1, 'OH <=> OH', {'OH': 1}, {'OH': 1}, True)]),
        [Case('case', 'Case', axis, StateData(temperature=temperature, mole_fractions=[(x,) for x in (0.01, 0.02, 0.08, 0.08)][:len(axis.values)]),
              RateData(net=[(x,) for x in (-2, 2, 3, 1)][:len(axis.values)]), conditions={'temperature': ConditionValue(1500, 'K')})],
    )


def test_nonuniform_integration_clips_and_splits_crossings():
    assert integrate_nonuniform([0, 1, 3], [0, 2, 2], 0, 3) == pytest.approx((5, 5, 0))
    assert integrate_nonuniform([0, 1], [-1, 1], 0, 1) == pytest.approx((0, 0.25, 0.25))
    assert integrate_nonuniform([0, 1, 3], [0, 2, 2], 0.5, 2.5) == pytest.approx((3.75, 3.75, 0))
    assert integrate_nonuniform([0, 1, 3], [None, 2, 2], 1, 3) == pytest.approx((4, 4, 0))
    assert integrate_nonuniform([0, 1, 3], [None, 2, 2], 0.5, 3) == (None, None, None)


def test_nonuniform_ignition_maximum_and_oh_ties():
    data = sample(Axis('time', 's', [0.0, 0.008, 0.012, 0.021]), temperature=[300, 301, 381, 389])
    rep = extract_representative(data, 'case', RepresentativeRule('ignition_max_dtdt'))
    assert rep.selected_frame_index == 2
    assert rep.selected_coordinate == 0.012
    assert rep.interval == (0, 0.021)
    oh = extract_representative(data, 'case', RepresentativeRule('ignition_oh_peak'))
    assert oh.selected_frame_index == 2
    assert any('并列' in note for note in oh.diagnostics)
    with pytest.raises(ValueError, match='等温或无可分辨温升'):
        extract_representative(solve_psr(), 'psr-startup', RepresentativeRule('ignition_max_dtdt'))


@pytest.mark.parametrize(('rule', 'axis', 'unit'), [('time_integral', 'time', 'kmol/m³'), ('distance_integral', 'distance', 'kmol/(m²·s)')])
def test_representative_integrals_keep_units_and_direction_parts(rule, axis, unit):
    data = sample(Axis(axis, 's' if axis == 'time' else 'm', [0, 1]))
    rep = extract_representative(data, 'case', RepresentativeRule(rule, interval=Interval(0, 1)))
    assert (rep.rate_unit, rep.selected_frame_index, rep.selected_coordinate) == (unit, None, None)
    assert (rep.net_rates, rep.positive_net_integral, rep.negative_net_integral) == ((0,), (0.5,), (0.5,))
    assert asdict(rep)['conditions']['temperature']['unit'] == 'K'
    with pytest.raises(ValueError):
        extract_representative(data, 'case', RepresentativeRule(rule, interval=Interval(0, 2)))


def test_steady_fallback_is_explicit_and_frame_rule_is_validated():
    data = sample(Axis('time', 's', [0, 1]))
    rep = extract_representative(data, 'case', RepresentativeRule('steady'))
    assert rep.selected_frame_index == 1 and '未见求解收敛标记，按指定终点展示' in rep.diagnostics
    assert extract_representative(data, 'case', RepresentativeRule('explicit_frame', frame_index=0)).net_rates == (-2,)
    with pytest.raises(ValueError):
        extract_representative(data, 'case', RepresentativeRule('explicit_frame'))


def test_temperature_and_blend_sweeps_have_physical_axes_and_convergence():
    temperatures = default_gri30_temperature_sweep()
    blend = default_gri30_h2_blend_sweep()
    for data in (temperatures, blend):
        assert len(data.cases) == 3
        assert all(case.metadata['converged'] is True and case.axis.kind == 'parameter' for case in data.cases)
    assert [case.id for case in temperatures.cases] == ['psr-steady-T1300', 'psr-steady-T1500', 'psr-steady-T1700']
    assert [case.id for case in blend.cases] == ['psr-steady-H2-00', 'psr-steady-H2-30', 'psr-steady-H2-60']
    assert [case.axis.values for case in temperatures.cases] == [(1300,), (1500,), (1700,)]
    assert [case.axis.values for case in blend.cases] == [(0,), (0.3,), (0.6,)]
    assert all(case.conditions['h2_mole_fraction'].basis == 'fuel_mole' for case in blend.cases)
    co = next(i for i, species in enumerate(temperatures.mechanism.species) if species.name == 'CO')
    oh = next(i for i, species in enumerate(blend.mechanism.species) if species.name == 'OH')
    co_low, co_mid, _ = (c.state.mole_fractions[0][co] for c in temperatures.cases)
    assert co_low > co_mid
    oh_low, oh_mid, oh_high = (c.state.mole_fractions[0][oh] for c in blend.cases)
    assert oh_low < oh_mid < oh_high


def test_explicit_optional_startup_is_separate_from_the_single_steady_case():
    data = solve_psr_sweep([('steady', 'Steady', PSRConfig(startup_frames=2), {})], include_startup_for='steady')
    assert [case.axis.kind for case in data.cases] == ['parameter', 'time']
    assert len(data.cases[0].axis.values) == 1
