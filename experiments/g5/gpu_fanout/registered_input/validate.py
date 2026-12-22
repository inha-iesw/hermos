"""A synchronous all-byte check, with a matched 16-byte status read on both paths."""
import ctypes as c


class Validator:
    """Reuse one two-word result and reject any GPU-side mismatch."""

    def __init__(self, stream, size, library):
        import torch
        self.stream = stream
        self.size = size
        self.device = torch.zeros(2, dtype=torch.int64, device=stream.device)
        self.host = torch.empty(2, dtype=torch.int64, pin_memory=True)
        self.values = (c.c_uint64 * 2).from_address(self.host.data_ptr())
        self.call = c.CDLL(library).check_gpu
        self.call.argtypes = [c.c_void_p, c.c_size_t, c.c_void_p, c.c_void_p, c.c_void_p]
        self.call.restype = c.c_int
        self.params = (size, self.device.data_ptr(), self.host.data_ptr(), stream.cuda_stream)
        torch.cuda.synchronize()

    def __call__(self, tensor):
        if (tensor.numel() != self.size or tensor.element_size() != 1
                or not tensor.is_contiguous() or tensor.device != self.stream.device):
            raise ValueError("unexpected tensor layout or device")
        error = self.call(tensor.data_ptr(), *self.params)
        if error:
            raise RuntimeError(f"CUDA validator failed with {error}")
        if self.values[1]:
            raise RuntimeError(f"corrupted payload in frame {self.values[0]}")
        return self.values[0]
