// Part of OpenDeck 2.1.3 by Chris Glaske, AGPL-3.0. Changed for Papyrus on 2026-12-24: the safelist.
// Rebuild: npx tailwindcss@3.4.1 -c tailwind.config.js -i input.css -o tailwind-build.css --minify
module.exports = {
    content: ["./*.html", "./js/**/*.js"],
    // In the original build and in no source file; kept because saved templates may use them.
    safelist: [
        'bg-gradient-to-t', 'drop-shadow-[0_0_15px_var(--accent-color)]', 'drop-shadow-[0_0_20px_var(--accent-color)]',
        'from-[#020617]', 'gap-16', 'hover:bg-slate-700/50', 'left-12', 'mb-28', 'mt-10', 'placeholder-slate-600', 'resize-y',
        'right-12', 'ring-1', 'ring-slate-700/50', 'shadow-[0_0_15px_var(--accent-color)]', 'text-9xl', 'text-orange-500',
        'top-4', 'via-transparent', 'w-56',
    ],
    theme: {
        extend: {},
    },
    plugins: [],
}
