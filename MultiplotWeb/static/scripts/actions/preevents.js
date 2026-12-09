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
        let copyResetTimer = null;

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
                if (copyResetTimer) {
                    clearTimeout(copyResetTimer);
                    copyResetTimer = null;
                }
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

            const uploadId = response.headers.get('X-Preevents-Upload-Id');
            const relativeDirectUrl = uploadId
                ? `${prefix}preeventsUpload/${encodeURIComponent(uploadId)}`
                : `${prefix}hotlinkImage?${params.toString()}`;
            const directUrl = new URL(relativeDirectUrl, window.location.href).href;

            const contentType = (response.headers.get('Content-Type') || '').split(';')[0].trim().toLowerCase();
            const extMap = {
                'image/png': 'png',
                'image/jpeg': 'jpg',
                'image/webp': 'webp',
                'image/gif': 'gif',
            };
            const ext = extMap[contentType] || 'png';
            const safeTimestamp = String(timestamp).replace(/:/g, '-').replace(/[^a-zA-Z0-9._-]/g, '_');
            const filename = `${['HotLINK', volcano, device, safeTimestamp].filter(Boolean).join('_').replace(/\s+/g, '_')}.${ext}`;

            const copyBtn = $('<button>', {
                type: 'button',
                class: 'mp-popup-btn',
                text: 'Copy Link',
                title: directUrl,
            });
            copyBtn.on('click', async () => {
                const copied = await copyToClipboard(directUrl);
                copyBtn.text(copied ? 'Copied!' : 'Copy failed');
                if (copyResetTimer) {
                    clearTimeout(copyResetTimer);
                }
                copyResetTimer = setTimeout(() => {
                    copyBtn.text('Copy Link');
                    copyResetTimer = null;
                }, 1800);
            });

            const downloadLink = $('<a>', {
                class: 'mp-popup-btn mp-popup-btn-primary',
                href: objectUrl,
                download: filename,
                text: 'Download',
            });

            popup.setFooter([copyBtn, downloadLink]);
        } catch (err) {
            if (err.name === 'AbortError' || popup.isClosed()) {
                return;
            }
            console.error('Error fetching HotLINK image:', err);
            popup.setError('Network error while fetching HotLINK image.');
        }
    }
}

async function copyToClipboard(text) {
    if (navigator.clipboard && window.isSecureContext) {
        try {
            await navigator.clipboard.writeText(text);
            return true;
        } catch {
            // Fall through to legacy textarea fallback
        }
    }

    const tempInput = document.createElement('textarea');
    tempInput.value = text;
    tempInput.setAttribute('readonly', '');
    tempInput.style.position = 'fixed';
    tempInput.style.opacity = '0';
    document.body.appendChild(tempInput);
    tempInput.select();
    let ok = false;
    try {
        ok = document.execCommand('copy');
    } catch {
        ok = false;
    }
    tempInput.remove();
    return ok;
}

