const actionRegistry = loadUserModules('actions');

export async function attachPlotAction(plotElement, plotType, context = {}) {
    const actionFunc = await getFunc(actionRegistry, plotType);
    if (!actionFunc || !plotElement || typeof plotElement.on !== 'function') {
        return;
    }

    plotElement.on('plotly_click', (eventData) => {
        actionFunc.call(plotElement, eventData, context);
    });

    plotElement.on('plotly_hover', () => {
        const dragLayer = plotElement.querySelector('.nsewdrag');
        if (dragLayer) {
            dragLayer.style.cursor = 'pointer';
        }
    });

    plotElement.on('plotly_unhover', () => {
        const dragLayer = plotElement.querySelector('.nsewdrag');
        if (dragLayer) {
            dragLayer.style.cursor = '';
        }
    });
}
