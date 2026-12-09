export class RemoteSensing {
    static async HotLINKRadiativePower(eventData, { args } = {}) {
        const point = eventData?.points?.[0];
        if (!point) {
            return;
        }

        // Prefer the original untouched ISO timestamp from trace data over Plotly's reformatted point.x
        const timestamp = point.data?.x?.[point.pointIndex] ?? point.x;
        const device = point.data?.name;
        const volcano = args?.volcano ?? $('#multiplot-volcano').val();

        const params = new URLSearchParams({
            volcano,
            timestamp,
        });

        if (device) {
            params.set('device', device);
        }

        if (args?.addArgs) {
            const addParams = new URLSearchParams(args.addArgs);
            const subFeature = addParams.get('subFeature');
            if (subFeature && subFeature !== '__NONE__') {
                params.set('subFeature', subFeature);
            }
        }

        const controller = new AbortController();
        let objectUrl = null;

        const titleParts = [volcano];
        if (device) {
            titleParts.push(device);
        }
        titleParts.push(point.x);

        const popup = openPopup({
            title: titleParts.join(' — '),
            loadingText: 'Fetching HotLINK image...',
            onClose: () => {
                controller.abort();
                if (objectUrl) {
                    URL.revokeObjectURL(objectUrl);
                    objectUrl = null;
                }
            },
        });

        try {
            const response = await fetch(`${prefix}hotlinkImage?${params.toString()}`, {
                signal: controller.signal,
            });

            if (popup.isClosed()) {
                return;
            }

            if (!response.ok) {
                const detail = (await response.text()).trim();
                if (response.status === 404) {
                    popup.setError(detail || 'No image available for this observation.');
                } else {
                    popup.setError(detail || `Unable to load image (HTTP ${response.status}).`);
                }
                return;
            }

            const blob = await response.blob();
            if (popup.isClosed()) {
                return;
            }

            objectUrl = URL.createObjectURL(blob);
            const img = $('<img>', {
                src: objectUrl,
                alt: `HotLINK image for ${volcano} at ${point.x}`,
                class: 'mp-popup-image',
            });
            popup.setContent(img);
        } catch (err) {
            if (err.name === 'AbortError' || popup.isClosed()) {
                return;
            }
            console.error('Error fetching HotLINK image:', err);
            popup.setError('Network error while fetching HotLINK image.');
        }
    }
}
