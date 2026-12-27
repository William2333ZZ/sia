# Third-party notices

This repository contains code and text from the third-party works listed here.
Each entry gives the upstream project, the copyright line and license as upstream states them, and the files in this repository that come from that project.

## Where the copied files are

The `master` branch holds two vendored skill packs under `kernel/vendor/`.
Each pack keeps its upstream `LICENSE` file.

The code from LoopForge, Orca, and Orbis is in SIA's own part.
A copy of one version of that part is on `master`.
Every version is on the `sia-live` branch, the `sia/*` branches, and the pull requests that publish SIA running versions.
The files under `docs/research/` that the tables below name are on those branches only.
So are the files marked "until version N": later versions of SIA's own part, and `master`, no longer have them.
The code first appeared in commit `64be87e`.
To list the branches and pull requests that carry that commit, run `git for-each-ref --contains 64be87e`.

## pstack

- Upstream: <https://github.com/cursor/plugins/tree/main/pstack>, plugin version 0.15.51.
- Copyright line: `Copyright (c) 2026 Lauren Tan`
- License: MIT.
- Files here: `kernel/vendor/pstack/`.
  It is an unchanged copy of the Claude Code build of the plugin: `.claude-plugin/`, `agents/`, `docs/`, `skills/`, and `LICENSE`.

```text
MIT License

Copyright (c) 2026 Lauren Tan

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Matt Pocock's skills

- Upstream: <https://github.com/mattpocock/skills>, plugin `mattpocock-skills` version 1.3.2, commit `9169c92c5e536f285f006f878095963b4afc675e`.
- Copyright line: `Copyright (c) 2026 Matt Pocock`
- License: MIT.
- Files here: `kernel/vendor/mattpocock-skills/`.
  It is an unchanged copy of the plugin's `.claude-plugin/`, `skills/`, and `LICENSE`.

```text
MIT License

Copyright (c) 2026 Matt Pocock

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## LoopForge

- Upstream: <https://github.com/Tencent/LoopForge>, read at commit `c382709c6734d815f1c09adf8f5dd68a7831a3bd`.
- Copyright line: `Copyright (C) 2026 Tencent. All rights reserved.`
- License: MIT for LoopForge's own code.
  The LoopForge `LICENSE` also lists third-party components that keep their own licenses.
  None of the files here come from those components.

The files here that come from LoopForge are in this table.

| LoopForge file | File here |
| --- | --- |
| `internal/domain/workflow_reject.go` | `sia/definition.py`, the `reject_to` and `max_reworks` checks |
| `internal/engine/workflow_graph.go`, function `validateNode` | `sia/definition.py`, the duplicate artifact name check |
| `internal/domain/workflow_reject_test.go`, `internal/engine/workflow_validate_split_test.go` | `sia/tests/test_absorbed_code.py` |
| `internal/domain/agent.go`, type `AgentDefinition` | `sia/role.py` |
| `internal/evolution/replay.go`, `internal/evolution/sop_metrics.go`, `docs/token-pricing.md` | `sia/metrics.py`, until version 327 |
| `migrations/seed/001_public_catalog.sql`, the `generic-product-delivery` workflow and its four roles | `sia/definitions/product-delivery.json`, `sia/definitions/product-delivery.roles.json`, until version 298 |
| The role prompts in `migrations/seed/001_public_catalog.sql` | Some sentences in `sia/definitions/hardware-review.roles.json`, until version 298 |
| Excerpts from the files above and from other LoopForge files | `docs/research/orca-loopforge-absorption.md` |

The LoopForge `LICENSE` file at that commit reads:

```text
Tencent is pleased to support the open source community by making LoopForge available.

Copyright (C) 2026 Tencent. All rights reserved.

LoopForge is licensed under MIT, except for the third-party components listed below, which remain licensed under their respective original terms. LoopForge does not impose any additional restrictions beyond those specified in the original licenses of these third-party components. Users are required to comply with all applicable terms and conditions of the original licenses.

In case you believe there have been errors in the attribution below, you may submit the concerns to us for review and correction.

Terms of the MIT License:
--------------------------------------------------------------------
Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice (including the next paragraph) shall be included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.


Dependencies and Licenses:

The below software in this distribution may have been modified by Tencent ("Tencent Modifications"). All Tencent Modifications are Copyright (C) Tencent.


Open Source Software Licensed under the MIT:
--------------------------------------------------------------------
1. superpowers
Copyright (c) 2025 Jesse Vincent
Please note this software has been modified by  Tencent in this distribution.
You may find the original code here: https://github.com/obra/superpowers
Terms of the MIT:
--------------------------------------------------------------------
MIT License

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

==================================================
End of the Attribution Notice of this project.
```

## Orca

- Upstream: <https://github.com/stablyai/orca>, read at commit `4d42370d60d2d8d59e088a5c181b945d0db29197`.
- Copyright line: `Copyright (c) 2026 Lovecast Inc.`
- License: MIT.

The files here that come from Orca are in this table.

| Orca file | File here |
| --- | --- |
| `src/shared/quoted-text-fence.ts` | `sia/untrusted.py`, until version 327 |
| `src/shared/automations/launch/automation-precheck.ts` | `sia/precheck.py`, until version 327 |
| Excerpts from Orca's source files and its `AGENTS.md` | `docs/research/orca-loopforge-absorption.md` |

```text
MIT License

Copyright (c) 2026 Lovecast Inc.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Orbis

- Upstream: <https://github.com/WGooold/Orbis>, read at commit `15b0e7262b4609559fd4dd31e34a8775b015acb5`.
- Copyright line: `Copyright (c) 2026 WGooold and Orbis contributors`
- License: MIT.
  The Orbis `THIRD-PARTY-NOTICES.md` lists no third-party source for the file copied here.
- Files here: `sia/ui/tokens.css`, until version 297, adapted from `packages/relay/src/web/tokens.css`.
  Its header keeps the Orbis copyright and license notice.

```text
MIT License

Copyright (c) 2026 WGooold and Orbis contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
