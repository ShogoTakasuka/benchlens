/**
 * ImageCropper Component
 * 
 * A full-screen image cropping interface using react-image-crop library.
 * Provides a "fixed image, movable crop box" experience similar to native photo apps.
 * 
 * Features:
 * - Multiple aspect ratio presets (Free, Original, Square, 9:16, 4:5, etc.)
 * - 90-degree rotation support (lossless: the whole picture is kept, the
 *   crop box simply follows the rotated picture; see utils/imageRotate.js)
 * - Orientation toggle (portrait/landscape) for fixed aspect ratios
 * - Touch and mouse interaction support
 * 
 * @module ImageCropper
 */

import React, { useState, useRef, useEffect } from 'react';
import ReactCrop, { convertToPixelCrop } from 'react-image-crop';
import 'react-image-crop/dist/ReactCrop.css';
import { loadImage, rotatedCanvas, displayCopy, cropFromCanvas } from '../utils/imageRotate';

// Longest side of the on-screen preview. The crop itself is always taken
// from the full-resolution rotated image, so this only bounds screen memory.
const DISPLAY_MAX_SIDE = 2048;

/**
 * Available aspect ratio presets for cropping
 * @constant {Array<{label: string, value: number|string|undefined}>}
 */
const ASPECT_RATIOS = [
    { label: 'Free', value: undefined },
    { label: 'Original', value: 'original' },
    { label: 'Square', value: 1 },
    { label: '9:16', value: 9 / 16 },
    { label: '4:5', value: 4 / 5 },
    { label: '5:7', value: 5 / 7 },
    { label: '3:4', value: 3 / 4 },
    { label: '3:5', value: 3 / 5 },
    { label: '2:3', value: 2 / 3 },
];

/**
 * ImageCropper - Full-screen image cropping component
 * 
 * @param {Object} props - Component props
 * @param {string} props.imageSrc - Source URL or data URI of the image to crop
 * @param {Function} props.onCropComplete - Callback function called with the cropped image Blob
 * @param {Function} props.onCancel - Callback function called when user cancels cropping
 * @returns {JSX.Element} Full-screen cropping interface
 * 
 * @example
 * <ImageCropper
 *   imageSrc="data:image/jpeg;base64,..."
 *   onCropComplete={(blob) => handleCroppedImage(blob)}
 *   onCancel={() => setShowCropper(false)}
 * />
 */
function ImageCropper({ imageSrc, onCropComplete, onCancel }) {
    const imgRef = useRef(null);
    const [crop, setCrop] = useState({
        unit: '%',
        x: 10,
        y: 10,
        width: 80,
        height: 80
    });
    const [completedCrop, setCompletedCrop] = useState(null);
    const [aspect, setAspect] = useState(undefined);
    const [originalAspect, setOriginalAspect] = useState(null);
    const [rotation, setRotation] = useState(0);

    // The picture shown to the user is the ORIGINAL rotated by `rotation`
    // (a real rotated image, not a CSS transform), so its layout box always
    // matches what is visible and nothing is cut off at the edges.
    const baseImgRef = useRef(null);       // decoded original
    const sourceCanvasRef = useRef(null);  // full-resolution rotated picture
    const [rotatedSrc, setRotatedSrc] = useState(null);
    const [preparing, setPreparing] = useState(true);

    // The picture is sized to the measured cropper area (not to 100vh), so
    // the crop box can always reach every edge of the picture.
    const areaRef = useRef(null);
    const [areaSize, setAreaSize] = useState(null);
    useEffect(() => {
        const el = areaRef.current;
        if (!el) return;
        const measure = () => setAreaSize({ w: el.clientWidth - 20, h: el.clientHeight - 20 });
        measure();
        const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(measure) : null;
        if (ro) ro.observe(el);
        window.addEventListener('resize', measure);
        return () => { if (ro) ro.disconnect(); window.removeEventListener('resize', measure); };
    }, []);

    useEffect(() => {
        let cancelled = false;
        let url = null;
        setPreparing(true);
        const ready = baseImgRef.current ? Promise.resolve(baseImgRef.current) : loadImage(imageSrc);
        ready.then((img) => {
            baseImgRef.current = img;
            const canvas = rotatedCanvas(img, rotation);
            sourceCanvasRef.current = canvas;
            return displayCopy(canvas, DISPLAY_MAX_SIDE);
        }).then((d) => {
            if (cancelled) { URL.revokeObjectURL(d.url); return; }
            url = d.url;
            setRotatedSrc(d.url);
            setPreparing(false);
        }).catch((e) => {
            console.error('Rotate failed:', e);
            if (!cancelled) setPreparing(false);
        });
        return () => { cancelled = true; if (url) URL.revokeObjectURL(url); };
    }, [imageSrc, rotation]);

    // When the image loads, capture its natural dimensions for "Original" aspect ratio
    // Runs for the initial picture and again after every rotation (the
    // rotated picture is a new <img>): the "Original" aspect follows the
    // rotated picture, and the pixel crop is recomputed from the percent crop
    // so "Done" right after a rotation uses the new geometry.
    const onImageLoad = (e) => {
        const img = e.currentTarget;
        setOriginalAspect(img.naturalWidth / img.naturalHeight);
        const pct = (crop && crop.unit === '%') ? crop : { unit: '%', x: 10, y: 10, width: 80, height: 80 };
        setCrop(pct);
        setCompletedCrop(convertToPixelCrop(pct, img.width, img.height));
    };

    // Get effective aspect ratio for the crop box
    const getEffectiveAspect = () => {
        if (aspect === 'original') return originalAspect;
        return aspect; // undefined means free
    };

    // Handle aspect ratio change - immediately update the crop box
    const handleAspectChange = (newAspect) => {
        setAspect(newAspect);

        // If no image loaded yet, just set the aspect
        if (!imgRef.current) return;

        // Calculate effective aspect ratio
        let effectiveAspect;
        if (newAspect === 'original') {
            effectiveAspect = originalAspect;
        } else if (newAspect === undefined) {
            // Free mode - don't change the crop box
            return;
        } else {
            effectiveAspect = newAspect;
        }

        if (!effectiveAspect) return;

        // Calculate new crop dimensions based on aspect ratio
        // Use percentage units, centered on the image
        const imageAspect = imgRef.current.width / imgRef.current.height;

        let newWidth, newHeight;

        if (effectiveAspect > imageAspect) {
            // Crop is wider than image - constrain by width
            newWidth = 80;
            newHeight = (80 / effectiveAspect) * imageAspect;
        } else {
            // Crop is taller than image - constrain by height
            newHeight = 80;
            newWidth = (80 * effectiveAspect) / imageAspect;
        }

        // Center the crop box
        const newX = (100 - newWidth) / 2;
        const newY = (100 - newHeight) / 2;

        const newCrop = {
            unit: '%',
            x: newX,
            y: newY,
            width: newWidth,
            height: newHeight
        };

        setCrop(newCrop);
        setCompletedCrop(newCrop);
    };

    // Toggle between portrait and landscape for fixed aspect ratios
    const toggleOrientation = () => {
        if (aspect && aspect !== 'original' && aspect !== 1) {
            setAspect(1 / aspect);
        }
    };

    // Rotate the picture by 90 degrees clockwise. The crop box turns with
    // it: the same region of the picture stays selected (its percent
    // coordinates are mapped through the rotation, so its width/height
    // swap), and a fixed aspect ratio flips between portrait and landscape.
    const rotate90 = () => {
        setRotation((prev) => (prev + 90) % 360);
        setCrop((c) => {
            if (!c || c.unit !== '%') return { unit: '%', x: 10, y: 10, width: 80, height: 80 };
            return { unit: '%', x: 100 - (c.y + c.height), y: c.x, width: c.height, height: c.width };
        });
        setAspect((a) => (typeof a === 'number' && a !== 1) ? 1 / a : a);
    };

    // Generate the cropped image blob
    const handleSave = async () => {
        if (!completedCrop || !imgRef.current) {
            alert('Please select a crop area first.');
            return;
        }

        try {
            const blob = await cropFromCanvas(sourceCanvasRef.current, imgRef.current, completedCrop);
            if (!blob) {
                throw new Error('Cropped blob is empty');
            }
            onCropComplete(blob);
        } catch (e) {
            console.error('Crop failed:', e);
            alert('Failed to crop image: ' + e.message);
        }
    };

    return (
        <div style={{
            position: 'fixed', top: 0, left: 0, right: 0, bottom: 0,
            zIndex: 9999, backgroundColor: '#000', display: 'flex', flexDirection: 'column'
        }}>
            {/* Cropper Area */}
            <div ref={areaRef} style={{
                flex: 1,
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                overflow: 'auto',
                backgroundColor: '#111',
                padding: '10px'
            }}>
                {rotatedSrc ? (
                    <ReactCrop
                        key={rotatedSrc}
                        crop={crop}
                        onChange={(c, percentCrop) => setCrop(percentCrop)}
                        onComplete={(c) => setCompletedCrop(c)}
                        aspect={getEffectiveAspect()}
                        style={{ maxWidth: '100%' }}
                    >
                        <img
                            ref={imgRef}
                            src={rotatedSrc}
                            onLoad={onImageLoad}
                            alt="Crop preview"
                            style={{
                                display: 'block',
                                maxHeight: areaSize ? areaSize.h + 'px' : 'calc(100vh - 220px)',
                                maxWidth: areaSize ? areaSize.w + 'px' : '100%'
                            }}
                        />
                    </ReactCrop>
                ) : (
                    <div style={{ color: '#999', fontSize: '14px' }}>{preparing ? 'Preparing image...' : 'Could not load image'}</div>
                )}
            </div>

            {/* Controls Area */}
            <div style={{ backgroundColor: '#222', padding: '15px 10px', display: 'flex', flexDirection: 'column', gap: '15px' }}>

                {/* Tools Row */}
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: '20px', padding: '0 10px' }}>

                    {/* Rotate Button */}
                    <button onClick={rotate90} disabled={preparing} style={{ background: 'none', border: 'none', color: preparing ? '#666' : '#fff', fontSize: '24px', cursor: preparing ? 'default' : 'pointer' }} title="Rotate 90°">
                        ↻
                    </button>

                    {/* Orientation Toggle */}
                    <button
                        onClick={toggleOrientation}
                        disabled={!aspect || aspect === 'original' || aspect === 1}
                        style={{
                            background: 'none',
                            border: 'none',
                            color: aspect && aspect !== 'original' && aspect !== 1 ? '#fff' : '#444',
                            fontSize: '20px',
                            cursor: 'pointer'
                        }}
                        title="Toggle Orientation"
                    >
                        ↹
                    </button>
                </div>

                {/* Aspect Ratio Selector (Scrollable) */}
                <div style={{
                    display: 'flex',
                    overflowX: 'auto',
                    gap: '10px',
                    padding: '10px 0',
                    scrollbarWidth: 'none',
                    borderTop: '1px solid #333',
                    borderBottom: '1px solid #333'
                }}>
                    {ASPECT_RATIOS.map((item) => {
                        let isActive = false;
                        if (item.value === undefined && aspect === undefined) isActive = true;
                        if (item.value === 'original' && aspect === 'original') isActive = true;
                        if (typeof item.value === 'number' && typeof aspect === 'number') {
                            if (Math.abs(aspect - item.value) < 0.01 || Math.abs(aspect - (1 / item.value)) < 0.01) {
                                isActive = true;
                            }
                        }

                        return (
                            <button
                                key={item.label}
                                onClick={() => handleAspectChange(item.value)}
                                style={{
                                    flex: '0 0 auto',
                                    padding: '6px 12px',
                                    borderRadius: '16px',
                                    backgroundColor: isActive ? '#f7b500' : '#333',
                                    color: isActive ? '#000' : '#ccc',
                                    border: 'none',
                                    fontSize: '12px',
                                    fontWeight: '500',
                                    cursor: 'pointer',
                                    transition: 'all 0.2s'
                                }}
                            >
                                {item.label}
                            </button>
                        );
                    })}
                </div>

                {/* Footer Buttons */}
                <div style={{ display: 'flex', justifyContent: 'space-between', padding: '10px' }}>
                    <button
                        onClick={onCancel}
                        style={{ color: '#fff', background: 'transparent', border: '1px solid #666', padding: '8px 20px', borderRadius: '20px', cursor: 'pointer' }}
                    >
                        Cancel
                    </button>
                    <button
                        onClick={handleSave}
                        style={{ color: '#000', background: '#f7b500', border: 'none', padding: '8px 20px', borderRadius: '20px', fontWeight: 'bold', cursor: 'pointer' }}
                    >
                        Done
                    </button>
                </div>
            </div>
        </div>
    );
}

export default ImageCropper;
