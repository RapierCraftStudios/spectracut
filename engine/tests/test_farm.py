from spectracut_engine.farm import FarmConfig, Route, command_for, decode_cpu_command


def test_cpu_route_is_nice19_idle_and_serialised():
    argv = command_for(Route.CPU_IDLE, FarmConfig(), cmd="echo hi", workdir="~/engine-jobs/x")
    assert argv[:2] == ["ssh", "legion"]
    assert "forge-runner" in argv[-1] and "&&" not in argv[-1] and "'" not in argv[-1]
    inner = decode_cpu_command(argv)
    assert "nice -n19 ionice -c3" in inner and "flock" in inner and "cd ~/engine-jobs/x" in inner


def test_gpu_route_checks_vram_and_uses_job_folder():
    argv = command_for(Route.GPU_HEAVY, FarmConfig(), job="j1", script="scene.py", args=["a", "b"])
    s = argv[-1]
    assert argv[:2] == ["ssh", "main-pc"]
    assert "nvidia-smi" in s and "ABORT low VRAM" in s
    assert r"D:\SpectraCut\engine-jobs\j1" in s and "BelowNormal" in s and "--factory-startup" in s


def test_gpu_route_passes_each_arg_as_its_own_array_element():
    s = command_for(Route.GPU_HEAVY, FarmConfig(), job="j1", script="scene.py", args=["a", "b c"])[-1]
    assert "'--','a','b c')" in s
