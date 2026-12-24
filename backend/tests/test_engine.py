from engine.server import _load_error, measured_memory

LOG = """
load_tensors: loading model tensors, this can take a while... (load_mode = mmap)
load_tensors:        CUDA0 model buffer size =   100.00 MiB
load_tensors: loading model tensors, this can take a while... (load_mode = mmap)
load_tensors: offloaded 19/65 layers to GPU
load_tensors:   CPU_Mapped model buffer size =  3000.00 MiB
load_tensors:        CUDA0 model buffer size =  4403.50 MiB
llama_context:  CUDA_Host  output buffer size =     0.50 MiB
llama_kv_cache:        CPU KV buffer size =   700.00 MiB
llama_kv_cache:      CUDA0 KV buffer size =   300.00 MiB
llama_kv_cache: size = 1000.00 MiB (  8192 cells,  64 layers), K (f16):  500.00 MiB
sched_reserve:       CUDA0 compute buffer size =   560.00 MiB
"""


def test_reads_the_memory_the_engine_took() -> None:
    mib = 1024 * 1024
    assert measured_memory(LOG) == {
        "gpu": int(5263.5 * mib), "ram": int(3700.5 * mib), "gpu_layers": 19, "layers": 65,
    }
    assert measured_memory("")["gpu"] == 0


def test_a_build_without_graphics_support_moves_no_layers() -> None:
    log = "offloaded 31/31 layers to GPU\n   CPU_Mapped model buffer size =  100.00 MiB"
    assert measured_memory(log)["gpu_layers"] == 0


def test_explains_a_model_that_cannot_use_a_small_cache() -> None:
    log = "K cache type q8_0 with block size 32 does not divide n_embd_head_k=16"
    assert "Advanced" in _load_error(log)
