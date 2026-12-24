# Work render adoption (`render-reuse/1`)

An internal optimization of `work-render` (`runtime/render_reuse.py`). It adds no
global cache, no new request field and no QA approval. It is active only when the
caller installs a donor provider for the run (the batch-6 plan scheduler does; a
plain `editing_runtime.run` never adopts), and it never applies to
`work-batch-render`.

A render may adopt the bytes of an earlier render when every part of its
signature is equal: the document fingerprint, the explicit audio backend
request, the source-consumption request, the fingerprint of every
`runtime/*.py` file and the identity of every external tool (path, file hash,
identity hash, version). The typical case is the deliverable render of a revision
whose preview rendered the same document moments earlier: the delivered file is
then exactly the file A3 and A5 checked.

A donor qualifies only as an executed, successful `work-render` receipt that is
not itself an adoption or a timeline reuse. Before anything is copied, the donor's
receipt hash and the size and hash of every artifact that is copied or read again
(`qc/request.json`, `output-captions.json`, `output-visual-layers.json`) are checked; any mismatch, a missing donor or a signature difference
declines adoption (`render-reuse-declined.json` records why) and the render runs
normally. A change detected while copying is not a miss: the render fails with
`SHARED_TIMELINE_ARTIFACT_CHANGED`.

What the recipient does itself, never copied:

- binds the current Work head, version and candidate exactly as a native render;
- opens its own source-consumption session (`source-binding.json`);
- rewrites the files that name a version (`output-captions.json`,
  `output-visual-layers.json`, `render-binding.json`, `rendered-document.json`);
- reruns final technical media QC on the copied output (`qc/`).

`render-reuse.json` and `result.render_reuse` name the donor, its expected
receipt hash and the copied artifacts, with `execution:
REUSED_VERIFIED_NOT_EXECUTED` and `qa_inherited: false`. The donor's child
receipts are referenced in place, not presented as new execution.

No listening, viewing, style or content claim follows from adoption. The
existing revision QA invalidation is unchanged. Synthetic FFmpeg tests establish
the plumbing and byte identity of the delivered file with the donor, not
real-content quality or a general speedup. Copied task-local bytes do not isolate
against a malicious same-user process; the checks keep the source-binding threat
model of a native render.
