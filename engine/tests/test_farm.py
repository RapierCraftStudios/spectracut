from spectracut_engine.farm import FarmConfig, Route, command_for


def test_cpu_route_is_nice19_idle_and_serialised():
    argv = command_for(Route.CPU_IDLE, FarmConfig(), cmd="echo hi", workdir="~/engine-jobs/x")
    s = " ".join(argv)
    assert argv[:2] == ["ssh", "legion"]
    assert "nice -n19 ionice -c3" in s and "flock" in s and "forge-runner" in s


def test_gpu_route_checks_vram_and_uses_job_folder():
    argv = command_for(Route.GPU_HEAVY, FarmConfig(), job="j1", script="scene.py", args=["a", "b"])
    s = argv[-1]
    assert argv[:2] == ["ssh", "main-pc"]
    assert "nvidia-smi" in s and "ABORT low VRAM" in s
    assert r"D:\SpectraCut\engine-jobs\j1" in s and "BelowNormal" in s and "--factory-startup" in s
