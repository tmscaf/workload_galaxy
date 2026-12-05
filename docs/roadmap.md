# Roadmap

Planned, not yet built:

1. **Finish moving the Kubernetes and Network modules onto the core.** They share its settings
   now; their collectors still duplicate its graph, tables and API code.
2. **A shared front end.** Each module carries its own copy of the 3D engine and panels; the
   common parts should move to `core/web`, with each module supplying its node kinds, tables
   and panels.
3. **Adding modules from the page.** The Settings page configures the modules the shell is
   told about, and turns each on or off. Next: adding a module by URL from the same page,
   instead of listing it in the shell's own settings.
4. **Links between modules.** The same machine is a VM on the ESXi map, a device on the
   network map and a node on the Kubernetes map; selecting it in one should lead to the others.
5. **More modules.** Any source that can be drawn as nodes and connections.

Each part's changelog says what has already shipped: the [suite](../CHANGELOG.md), and one per
module beside its README.
