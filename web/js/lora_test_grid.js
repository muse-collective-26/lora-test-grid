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

      const strengthWidgets = STRENGTH_NAMES
        .map((name) => this.widgets.find((w) => w.name === name))
        .filter(Boolean);
      if (!strengthWidgets.length) return result;

      // Hide widgets in place (never remove them from this.widgets) so the
      // widgets_values array's length/order never changes -- ComfyUI
      // serializes positionally, and removing+reinserting widgets across a
      // save/load cycle desyncs saved values from the wrong widget slots
      // (this previously caused NaN values and clicks landing on the wrong
      // field after reloading a workflow saved with strengths hidden).
      const applyState = () => {
        const hide = !!master.value;
        for (const widget of strengthWidgets) {
          widget.hidden = hide;
        }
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
