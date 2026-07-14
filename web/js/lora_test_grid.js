const { app } = window.comfyAPI.app;

const STRENGTH_NAMES = [1, 2, 3, 4, 5, 6].map((i) => `strength_${i}`);

app.registerExtension({
  name: "MuseCollective.LoraTestGrid",
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== "LoraTestGrid") return;

    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      const result = onNodeCreated ? onNodeCreated.apply(this, arguments) : undefined;

      const master = this.widgets?.find((w) => w.name === "use_master_strength");
      if (!master) return result;

      // Holds {widget, index} entries for strength widgets currently removed from this.widgets.
      this._loraTestGridHiddenStrength = null;

      const applyState = () => {
        const shouldHide = !!master.value;
        const currentlyHidden = !!this._loraTestGridHiddenStrength;
        if (shouldHide === currentlyHidden) return;

        if (shouldHide) {
          const targets = STRENGTH_NAMES
            .map((name) => this.widgets.find((w) => w.name === name))
            .filter(Boolean)
            .map((widget) => ({ widget, index: this.widgets.indexOf(widget) }));

          // Remove highest index first so earlier indices stay valid mid-loop.
          [...targets].sort((a, b) => b.index - a.index).forEach(({ widget }) => {
            const idx = this.widgets.indexOf(widget);
            if (idx !== -1) this.widgets.splice(idx, 1);
          });

          this._loraTestGridHiddenStrength = targets.sort((a, b) => a.index - b.index);
        } else {
          const entries = this._loraTestGridHiddenStrength || [];
          for (const { widget, index } of entries) {
            const idx = Math.min(index, this.widgets.length);
            this.widgets.splice(idx, 0, widget);
          }
          this._loraTestGridHiddenStrength = null;
        }

        // Keep whatever width the user set; only grow/shrink height to fit the widgets.
        const [, computedHeight] = this.computeSize();
        this.setSize([this.size[0], computedHeight]);
        this.graph?.setDirtyCanvas(true, true);
      };

      const origCallback = master.callback;
      master.callback = function (...args) {
        const res = origCallback ? origCallback.apply(this, args) : undefined;
        applyState();
        return res;
      };

      applyState();
      return result;
    };
  },
});
