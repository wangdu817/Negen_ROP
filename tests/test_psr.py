import numpy as np
import pytest

from rn_pre.solvers import PSRConfig, solve_psr


def test_gri30_demo_keeps_physical_startup_and_steady_state_separate():
    config = PSRConfig()
    result = solve_psr(config)
    startup, steady = result.cases
    assert startup.axis.kind == "time"
    assert steady.axis.kind == "parameter"
    assert startup.axis.values[0] == 0.0
    assert startup.axis.values[-1] == config.startup_duration_s
    assert len(startup.axis.values) == config.startup_frames
    assert len(steady.axis.values) == 1
    assert len(result.mechanism.species) == 53
    assert len(result.mechanism.reactions) == 325
    assert len({reaction.id for reaction in result.mechanism.reactions}) == 325
    assert any(reaction.duplicate for reaction in result.mechanism.reactions)
    assert any(reaction.third_body for reaction in result.mechanism.reactions)

    assert np.allclose(startup.state.temperature, config.temperature_k, atol=1e-8, rtol=0)
    assert steady.state.pressure[0] == pytest.approx(config.pressure_pa)
    assert steady.metadata["converged"]
    assert steady.metadata["mass_balance"]["max_tolerance_ratio"] <= 1
    assert steady.metadata["open_species_balance"]["max_tolerance_ratio"] <= 1
    assert result.metadata["chemical_source_closure"]["max_tolerance_ratio"] <= 1

    methane_index = next(i for i, species in enumerate(result.mechanism.species) if species.name == "CH4")
    assert startup.state.mole_fractions[0][methane_index] > 0.09
    assert steady.state.mole_fractions[0][methane_index] < 0.001
    rates = startup.rates
    assert np.allclose(np.asarray(rates.forward) - np.asarray(rates.reverse), rates.net, atol=1e-10, rtol=1e-8)


def test_psr_rejects_invalid_input_and_respects_independent_initial_composition():
    with pytest.raises(ValueError, match="residence_time_s"):
        PSRConfig(residence_time_s=0)
    with pytest.raises(ValueError, match="mole amount"):
        solve_psr(PSRConfig(inlet_composition="N2:-1,CH4:1"))

    result = solve_psr(PSRConfig(initial_composition="N2:1", startup_frames=2, startup_duration_s=1.0))
    startup = result.cases[0]
    assert tuple(startup.axis.values) == (0.0, 1.0)
    nitrogen_index = next(i for i, species in enumerate(result.mechanism.species) if species.name == "N2")
    assert startup.state.mole_fractions[0][nitrogen_index] == pytest.approx(1.0)
    assert result.metadata["inlet_mole_fractions"][nitrogen_index] < 1.0
