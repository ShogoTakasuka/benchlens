/**
 * Small thumbnail of an existing upload, fetched only when it scrolls into
 * view (see utils/lazyImages.js; the page-level observer installed by
 * Uploader picks up the data-lazy-upload attribute).
 */
import React from 'react';
import { TRANSPARENT_GIF } from '../utils/lazyImages';

function LazyThumb(props) {
    return (
        <div style={{ width: '100%', height: props.height || '70px', borderRadius: '6px', border: '2px solid var(--color-light)', backgroundColor: '#f0f0f0', overflow: 'hidden' }}>
            <img
                src={TRANSPARENT_GIF}
                data-lazy-upload={props.uploadId}
                alt={props.alt || ''}
                style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }}
            />
        </div>
    );
}

export default LazyThumb;
