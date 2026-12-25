// Part of Papyrus, not of the original OpenDeck. Added 2026-12-24. AGPL-3.0, like OpenDeck.
//
// An exported or presented deck carries its styles, icons and fonts inside the file, so it opens
// without a network and asks no other computer for anything. Files are read synchronously because
// callers swap the current deck back as soon as getCompiledHTML() returns.

const offlineFileCache = new Map();

function readBundledFile(path) {
    if (!offlineFileCache.has(path)) {
        const request = new XMLHttpRequest();
        request.open('GET', new URL(path, document.baseURI).href, false);
        request.overrideMimeType('text/plain; charset=x-user-defined');
        request.send();
        if (!request.responseText) throw new Error('OpenDeck file missing: ' + path);
        offlineFileCache.set(path, request.responseText);
    }
    return offlineFileCache.get(path);
}

function bundledText(path) {
    const bytes = Uint8Array.from(readBundledFile(path), (char) => char.charCodeAt(0) & 0xff);
    return new TextDecoder().decode(bytes);
}

function bundledFontUrl(path) {
    const raw = readBundledFile(path);
    let binary = '';
    for (let i = 0; i < raw.length; i += 8192) {
        binary += String.fromCharCode(...Array.from(raw.slice(i, i + 8192), (char) => char.charCodeAt(0) & 0xff));
    }
    return `data:font/woff2;base64,${btoa(binary)}`;
}

function unicodeRangeIsUsed(face, codes) {
    const range = /unicode-range:([^;}]*)/.exec(face);
    if (!range) return true;
    return range[1].split(',').some((part) => {
        const [first, last] = part.trim().replace(/^U\+/i, '').split('-').map((hex) => parseInt(hex, 16));
        return codes.some((code) => code >= first && code <= (last || first));
    });
}

function embeddedFonts(fontSetting, text) {
    const codes = Array.from(new Set(text), (char) => char.codePointAt(0));
    const wanted = [fontSetting || 'Inter', 'Space Mono'];
    return (bundledText('vendor/fonts/fonts.css').match(/@font-face\s*\{[^}]*\}/g) || [])
        .filter((face) => wanted.some((name) => name.includes(/font-family:\s*'([^']+)'/.exec(face)[1])))
        .filter((face) => unicodeRangeIsUsed(face, codes))
        .map((face) => face.replace(/url\(([^)]+)\)/, (_all, path) => `url(${bundledFontUrl('vendor/fonts/' + path)})`))
        .join('\n');
}

function embeddedIcons(text) {
    const needed = { brands: text.includes('fa-brands'), regular: text.includes('fa-regular'), solid: true };
    return bundledText('vendor/fontawesome/css/all.min.css').replace(/@font-face\s*\{[^}]*\}/g, (face) => {
        const file = /webfonts\/(fa-(brands|regular|solid)-\d+\.woff2)/.exec(face);
        // The last faces repeat the same files under the names of version 4 and 5.
        if (!file || !needed[file[2]] || !/font-family:"Font Awesome 6/.test(face)) return '';
        return face.replace(/src:[^;}]*/, `src:url(${bundledFontUrl('vendor/fontawesome/webfonts/' + file[1])}) format("woff2")`);
    });
}

const OFFLINE_NOTICE = `<!--
This presentation includes parts of OpenDeck by Chris Glaske (https://github.com/chrisglaske/opendeck), changed for Papyrus, AGPL-3.0;
Tailwind CSS, MIT, Copyright (c) Tailwind Labs, Inc.;
Font Awesome Free 6.4.0 by @fontawesome, https://fontawesome.com, icons CC BY 4.0, fonts SIL OFL 1.1, code MIT, Copyright 2023 Fonticons, Inc.;
and fonts under the SIL Open Font License 1.1 (https://openfontlicense.org): Inter, Roboto, Playfair Display, Space Grotesk or Space Mono.
Your own text and pictures stay yours.
-->`;

function offlineHead(fontSetting, text) {
    const styles = [bundledText('tailwind-build.css'), embeddedIcons(text), embeddedFonts(fontSetting, text)];
    return `${OFFLINE_NOTICE}\n<style>${styles.join('\n')}</style>`;
}

// A font the user names must be installed: compare its text width with two unlike fallback fonts.
function fontIsInstalled(name) {
    const context = document.createElement('canvas').getContext('2d');
    return ['monospace', 'serif'].some((fallback) => {
        const width = (font) => { context.font = `72px ${font}`; return context.measureText('mmmwwwiiillGg09').width; };
        return width(`"${name.replace(/["\\]/g, '')}", ${fallback}`) !== width(fallback);
    });
}

window.offlineHead = offlineHead;
window.fontIsInstalled = fontIsInstalled;
