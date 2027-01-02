<!-- docs/UNITY.md — Markdown, peep (ZeroLemma). Unity Editor C# and shader guard setup guide. -->

# Unity Guide

**peep** guards Unity C# scripts (`Assets/**/*.cs`) and shaders (`.shader`, `.cginc`, `.hlsl`, `.compute`) while automatically excluding Unity's generated folders (`Library/`, `Temp/`, `Obj/`, `Logs/`, `Builds/`, `UserSettings/`) and `*.meta` files.

## 30-Second Setup

1. Open a terminal in your Unity project root (the folder containing `Assets/` and `ProjectSettings/`).
2. Connect Unity ignores and AI rules:

```bash
peep connect --tools unity
```

3. Verify readiness:

```bash
peep doctor
```

4. Start Live Guard:

```bash
peep guard
```

## What peep Catches in Unity Projects

- Stripped inspector and component attributes (`[SerializeField]`, `[RequireComponent(...)]`, `[Range(...)]`, `[Header(...)]`) via `ZL008`
- Gutted lifecycle methods (`Awake`, `Start`, `Update`, `FixedUpdate`) collapsed into stubs (`ZL006`)
- Removed null checks (`if (_rb == null) return;`) (`ZL004`)
- Empty or dummy-discard `catch (Exception e) { _ = e; }` blocks (`ZL003`)
- Deleted shader/compute functions (`vert`, `frag`, `CSMain`) or lazy `// ... existing code ...` placeholders (`ZL001`, `ZL002`)
- Broken cross-file C# callers tracked in `.zerolemma/graph.db` (`ZL009`)
