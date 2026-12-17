"""Write a copy of the Qwen2.5-Coder-14B GGUF with YaRN RoPE scaling enabled in its metadata.

Matches Qwen's documented config for Qwen2.5 long context:
  "rope_scaling": {"type": "yarn", "factor": 4.0, "original_max_position_embeddings": 32768}
Weights are copied unchanged; only metadata keys change.

  eval/tools/.venv/bin/python eval/tools/make_yarn_gguf.py <in.gguf> <out.gguf>
"""
import sys

import gguf
from gguf.scripts.gguf_new_metadata import MetadataDetails, copy_with_new_metadata

src, dst = sys.argv[1], sys.argv[2]
factor = float(sys.argv[3]) if len(sys.argv) > 3 else 4.0  # 4.0 = Qwen's documented 128K config; 2.0 = just enough for 64K
reader = gguf.GGUFReader(src, "r")
arch = reader.fields["general.architecture"].contents()
print("arch:", arch, "| context_length before:", reader.fields[f"{arch}.context_length"].contents(), "| factor:", factor)

new = {
    f"{arch}.rope.scaling.type": MetadataDetails(gguf.GGUFValueType.STRING, "yarn"),
    f"{arch}.rope.scaling.factor": MetadataDetails(gguf.GGUFValueType.FLOAT32, factor),
    f"{arch}.rope.scaling.original_context_length": MetadataDetails(gguf.GGUFValueType.UINT32, 32768),
    f"{arch}.context_length": MetadataDetails(gguf.GGUFValueType.UINT32, int(32768 * factor)),
}
writer = gguf.GGUFWriter(dst, arch=arch, endianess=reader.endianess)
copy_with_new_metadata(reader, writer, new, [])

check = gguf.GGUFReader(dst, "r")
for k in new:
    print("after:", k, "=", check.fields[k].contents())
