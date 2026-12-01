const plugin = require('tailwindcss/plugin');
const { CONTROL_TYPE_SCALE } = require('./design-token.cjs');

/**
 * @bisheng/ui tailwind preset — maps the semantic tokens in
 * `src/styles/tokens.css` to Tailwind classes. Consumers add:
 *
 *   presets: [require('@bisheng/ui/tailwind-preset')],
 *   content: [..., '../packages/ui/src/** / *.{ts,tsx}']
 *
 * client adopted this preset and deleted its duplicated theme keys — verified by
 * diffing the fully-resolved theme AND the compiled CSS before/after (identical
 * but for the order of the two pointer variants, which the preset now owns).
 * platform also consumes the preset, retaining app-specific legacy keys while
 * its component families migrate in batches.
 *
 * The CSS custom properties this file points at have a single definition too —
 * src/styles/tokens.css, which client loads from its entry. Change a token value
 * there and both the app and the docs site follow; there is no second copy.
 *
 * @type {Partial<import('tailwindcss').Config>}
 */
module.exports = {
  // 多端适配原则 §1: hover states are disabled on touch APP-WIDE — every
  // `hover:` utility compiles wrapped in a hover-capable media query.
  // Components keep using plain `hover:` (never a custom variant) so
  // tailwind-merge can still dedupe overrides.
  future: {
    hoverOnlyWhenSupported: true,
  },
  darkMode: ['class'],
  theme: {
    fontFamily: {
      // 基础-字体规范.md §1 — pure system stack.
      sans: [
        '-apple-system',
        'BlinkMacSystemFont',
        '"Segoe UI"',
        'Roboto',
        '"PingFang SC"',
        '"Hiragino Sans GB"',
        '"Microsoft YaHei"',
        '"Noto Sans CJK SC"',
        'sans-serif',
      ],
      mono: ['ui-monospace', '"SF Mono"', '"Cascadia Mono"', 'Consolas', '"Liberation Mono"', 'monospace'],
    },
    extend: {
      // Semantic type scale (基础-字体规范.md §2/§7) — values reference the
      // semantic CSS vars in tokens.css. Baseline sizes apply at every width;
      // mobile remaps remain available only behind an explicit root opt-in.
      fontSize: {
        'caption-sm': ['var(--text-caption-sm)', { lineHeight: 'var(--leading-caption-sm)', fontWeight: '400' }],
        caption: ['var(--text-caption)', { lineHeight: 'var(--leading-caption)', fontWeight: '400' }],
        'body-sm': ['var(--text-body-sm)', { lineHeight: 'var(--leading-body-sm)', fontWeight: '400' }],
        body: ['var(--text-body)', { lineHeight: 'var(--leading-body)', fontWeight: '400' }],
        h4: ['var(--text-h4)', { lineHeight: 'var(--leading-h4)', fontWeight: '500' }],
        h3: ['var(--text-h3)', { lineHeight: 'var(--leading-h3)', fontWeight: '500' }],
        h2: ['var(--text-h2)', { lineHeight: 'var(--leading-h2)', fontWeight: '500' }],
        h1: ['var(--text-h1)', { lineHeight: 'var(--leading-h1)', fontWeight: '500' }],
        display: ['var(--text-display)', { lineHeight: 'var(--leading-display)', fontWeight: '500' }],
        metric: ['var(--text-metric)', { lineHeight: 'var(--leading-metric)', fontWeight: '500' }],
        ...Object.fromEntries(CONTROL_TYPE_SCALE.map((s) => [
          s.name, [`var(${s.cssVar})`, { lineHeight: `var(${s.leadingVar})` }],
        ])),
      },
      colors: {
        // Brand accent — channel-triplet vars keep `/<alpha>` modifiers working;
        // the whole app's `blue-*` utilities follow the blue ⇄ green theme switch.
        'blue-main': 'rgb(var(--brand-main) / <alpha-value>)',
        blue: {
          50: 'rgb(var(--brand-50) / <alpha-value>)',
          100: 'rgb(var(--brand-100) / <alpha-value>)',
          200: 'rgb(var(--brand-200) / <alpha-value>)',
          300: 'rgb(var(--brand-300) / <alpha-value>)',
          400: 'rgb(var(--brand-400) / <alpha-value>)',
          500: 'rgb(var(--brand-500) / <alpha-value>)',
          600: 'rgb(var(--brand-600) / <alpha-value>)',
          700: 'rgb(var(--brand-700) / <alpha-value>)',
          800: 'rgb(var(--brand-800) / <alpha-value>)',
          900: 'rgb(var(--brand-900) / <alpha-value>)',
        },
        // Page surface: white in light, #121212 in dark.
        'bg-page': 'rgb(var(--bg-page) / <alpha-value>)',
        // Button semantic tokens (组件-Button按钮.md §5.1)
        'btn-gray-text': 'rgb(var(--btn-gray-text) / <alpha-value>)',
        'btn-gray-solid-bg': 'rgb(var(--btn-gray-solid-bg) / <alpha-value>)',
        'btn-gray-border': 'rgb(var(--btn-gray-border) / <alpha-value>)',
        'btn-fill-1': 'rgb(var(--btn-fill-1) / <alpha-value>)',
        'btn-fill-2': 'rgb(var(--btn-fill-2) / <alpha-value>)',
        'btn-fill-3': 'rgb(var(--btn-fill-3) / <alpha-value>)',
        'btn-fill-4': 'rgb(var(--btn-fill-4) / <alpha-value>)',
        'btn-danger': 'rgb(var(--btn-danger) / <alpha-value>)',
        'btn-danger-hover': 'rgb(var(--btn-danger-hover) / <alpha-value>)',
        'btn-danger-active': 'rgb(var(--btn-danger-active) / <alpha-value>)',
        'btn-disabled-border': 'rgb(var(--btn-disabled-border) / <alpha-value>)',
        'btn-disabled-bg': 'rgb(var(--btn-disabled-bg) / <alpha-value>)',
        'btn-disabled-text': 'rgb(var(--btn-disabled-text) / <alpha-value>)',
        // Tooltip surface (组件-Tooltip文字提示.md §3) — solid, dark in BOTH
        // color modes (see tokens.css for why it is not the gray ramp).
        tooltip: 'rgb(var(--tooltip-bg) / <alpha-value>)',
        // Switch semantic tokens (组件-Switch开关.md §4) — OFF track + its hover.
        'switch-off': 'rgb(var(--switch-off-bg) / <alpha-value>)',
        'switch-off-hover': 'rgb(var(--switch-off-bg-hover) / <alpha-value>)',
        // Arco semantic layer (基础-色彩规范.md §2/§3/§7) — primitives are
        // intentionally NOT wired so components can't bypass semantic names.
        'text-1': 'rgb(var(--text-1) / <alpha-value>)',
        'text-2': 'rgb(var(--text-2) / <alpha-value>)',
        'text-3': 'rgb(var(--text-3) / <alpha-value>)',
        'text-4': 'rgb(var(--text-4) / <alpha-value>)',
        'fill-1': 'rgb(var(--fill-1) / <alpha-value>)',
        'fill-2': 'rgb(var(--fill-2) / <alpha-value>)',
        'fill-3': 'rgb(var(--fill-3) / <alpha-value>)',
        'fill-4': 'rgb(var(--fill-4) / <alpha-value>)',
        'border-base': 'rgb(var(--border-base) / <alpha-value>)',
        'border-deep': 'rgb(var(--border-deep) / <alpha-value>)',
        success: {
          DEFAULT: 'rgb(var(--success) / <alpha-value>)',
          hover: 'rgb(var(--success-hover) / <alpha-value>)',
          active: 'rgb(var(--success-active) / <alpha-value>)',
          tint: 'rgb(var(--success-tint) / <alpha-value>)',
        },
        warning: {
          DEFAULT: 'rgb(var(--warning) / <alpha-value>)',
          hover: 'rgb(var(--warning-hover) / <alpha-value>)',
          active: 'rgb(var(--warning-active) / <alpha-value>)',
          tint: 'rgb(var(--warning-tint) / <alpha-value>)',
        },
        danger: {
          DEFAULT: 'rgb(var(--danger) / <alpha-value>)',
          hover: 'rgb(var(--danger-hover) / <alpha-value>)',
          active: 'rgb(var(--danger-active) / <alpha-value>)',
          tint: 'rgb(var(--danger-tint) / <alpha-value>)',
        },
        // Tag frozen exceptions (基础-色彩规范 §4) — `bg-tag-approving-tint
        // text-tag-approving` and the skill pair. Same DEFAULT/tint shape as
        // the functional colors above; these two never follow the brand theme.
        'tag-approving': {
          DEFAULT: 'rgb(var(--tag-approving) / <alpha-value>)',
          tint: 'rgb(var(--tag-approving-tint) / <alpha-value>)',
        },
        'tag-skill': {
          DEFAULT: 'rgb(var(--tag-skill) / <alpha-value>)',
          tint: 'rgb(var(--tag-skill-tint) / <alpha-value>)',
        },
        // Citation badge, web source (组件-Badge徽标.md §2) — the same frozen
        // purple under its own use-name; never follows the brand theme either.
        'citation-web': {
          DEFAULT: 'rgb(var(--citation-web) / <alpha-value>)',
          tint: 'rgb(var(--citation-web-tint) / <alpha-value>)',
        },
      },
      // Radius token scale (rounded-md/lg used by Button sizes: 6/8px).
      borderRadius: {
        lg: 'var(--radius)',
        md: 'calc(var(--radius) - 2px)',
        sm: 'calc(var(--radius) - 4px)',
        // Top rung of the ladder (design-token.cjs RADIUS); Tailwind stops at 3xl.
        '4xl': '2rem',
      },
      // Two shadow tiers only (基础-圆角与阴影规范.mdx §2.1): `shadow-popup` for
      // click-away overlays (dropdown, popover, toast), `shadow-modal` for
      // interrupting ones (dialog, drawer). Tailwind's shadow-sm/md/lg/xl
      // presets are off-spec and must not be used.
      boxShadow: {
        popup: 'var(--shadow-popup)',
        modal: 'var(--shadow-modal)',
        // `shadow-focus` is the control focus RING (组件-Input输入框.md §5.1),
        // not a third elevation tier — see the exception note in tokens.css.
        // The geometry is spelled out here rather than carried in a var so the
        // color resolves ON THE ELEMENT: a field in error / warning overrides
        // `--shadow-focus-ring` and the ring follows.
        focus: '0 0 0 2px rgb(var(--shadow-focus-ring))',
      },
      // Overlay stacking (组件-Modal弹窗.md §5 / design-token.cjs Z_INDEX) — the
      // only four layers there are. `z-modal` < `z-popover` < `z-toast` <
      // `z-tooltip`; anything else is a hand-rolled value and off-spec.
      zIndex: {
        modal: 'var(--z-modal)',
        popover: 'var(--z-popover)',
        toast: 'var(--z-toast)',
        tooltip: 'var(--z-tooltip)',
      },
      // Transition motion for the notice family (组件-Toast轻提示.md §7 /
      // 组件-Notification通知提醒.md §7). Declared as theme values rather than
      // written inline as `duration-[240ms]` / `ease-[cubic-bezier(…)]`: client
      // also loads tailwindcss-animate, which registers its own `duration-*` /
      // `ease-*` (animation-duration / animation-timing-function), so an
      // ARBITRARY value matches two utilities and Tailwind silently drops it —
      // the transition then runs at the 150ms default with the default curve.
      // Named values compile on both sides without ambiguity.
      transitionDuration: {
        160: '160ms',
        240: '240ms',
      },
      transitionTimingFunction: {
        // The one easing every toast / notification transition uses.
        notice: 'cubic-bezier(0.2, 0, 0, 1)',
      },
      keyframes: {
        // Implicit start and end colors use the cell's normal stripe or hover color.
        'search-result-highlight': {
          '7%, 84%': { backgroundColor: 'rgb(var(--brand-50))' },
        },
        // Tooltip motion (组件-Tooltip文字提示.md 落地 §7): 150ms fade in,
        // 100ms fade out. Fade only — a tooltip that also moves reads as a
        // panel sliding in rather than a label appearing.
        'tooltip-in': {
          from: { opacity: '0' },
          to: { opacity: '1' },
        },
        'tooltip-out': {
          from: { opacity: '1' },
          to: { opacity: '0' },
        },
        'modal-overlay-in': {
          from: { opacity: '0' },
          to: { opacity: '1' },
        },
        'modal-overlay-out': {
          from: { opacity: '1' },
          to: { opacity: '0' },
        },
        // `scale` (the standalone property), NOT `transform: scale()` — the card
        // is centred with `translate(-50%, -50%)` on the desktop档 and with
        // `inset: 0` on the phone档, so the animation must not own `transform`.
        'modal-content-in': {
          from: { opacity: '0', scale: '0.96' },
          to: { opacity: '1', scale: '1' },
        },
        'modal-content-out': {
          from: { opacity: '1' },
          to: { opacity: '0' },
        },
        // Select / Dropdown panel motion (组件-Select选择器.md §8): fade in while
        // sliding 4px in from the trigger's side, fade out in place. `translate`
        // (the standalone property), not `transform`, so it never fights a
        // positioning transform.
        'popup-in-down': {
          from: { opacity: '0', translate: '0 -4px' },
          to: { opacity: '1', translate: '0 0' },
        },
        'popup-in-up': {
          from: { opacity: '0', translate: '0 4px' },
          to: { opacity: '1', translate: '0 0' },
        },
        'popup-in-right': {
          from: { opacity: '0', translate: '-4px 0' },
          to: { opacity: '1', translate: '0 0' },
        },
        'popup-in-left': {
          from: { opacity: '0', translate: '4px 0' },
          to: { opacity: '1', translate: '0 0' },
        },
        'popup-out': {
          from: { opacity: '1' },
          to: { opacity: '0' },
        },
      },
      animation: {
        'search-result-highlight': 'search-result-highlight var(--search-result-highlight-duration) ease-in-out',
        'tooltip-in': 'tooltip-in 150ms cubic-bezier(0.2, 0, 0, 1)',
        'tooltip-out': 'tooltip-out 100ms cubic-bezier(0.2, 0, 0, 1)',
        // Modal / dialog motion (组件-Modal弹窗.md §6): 200ms in (fade + 96%→100%),
        // 160ms out (fade ONLY — shrinking on exit reads as "it went back
        // somewhere"). Same curve both ways.
        'modal-overlay-in': 'modal-overlay-in 200ms cubic-bezier(0.2, 0, 0, 1)',
        'modal-overlay-out': 'modal-overlay-out 160ms cubic-bezier(0.2, 0, 0, 1)',
        'modal-content-in': 'modal-content-in 200ms cubic-bezier(0.2, 0, 0, 1)',
        'modal-content-out': 'modal-content-out 160ms cubic-bezier(0.2, 0, 0, 1)',
        // Same 150 / 100ms pair as the tooltip.
        'popup-in-down': 'popup-in-down 150ms cubic-bezier(0.2, 0, 0, 1)',
        'popup-in-up': 'popup-in-up 150ms cubic-bezier(0.2, 0, 0, 1)',
        'popup-in-right': 'popup-in-right 150ms cubic-bezier(0.2, 0, 0, 1)',
        'popup-in-left': 'popup-in-left 150ms cubic-bezier(0.2, 0, 0, 1)',
        'popup-out': 'popup-out 100ms cubic-bezier(0.2, 0, 0, 1)',
      },
    },
  },
  plugins: [
    plugin(({ addUtilities }) => {
      // Shared exception to native scrollbars: hide them without disabling scrolling.
      addUtilities({
        '.no-scrollbar, .scrollbar-hide': {
          'scrollbar-width': 'none',
          '-ms-overflow-style': 'none',
          '&::-webkit-scrollbar': { display: 'none', width: '0', height: '0' },
        },
      });
    }),
    plugin(({ addVariant }) => {
      // Primary input: mouse + hover vs touch / coarse pointer.
      addVariant('fine-pointer', '@media (hover: hover) and (pointer: fine)');
      addVariant('coarse-pointer', '@media not ((hover: hover) and (pointer: fine))');
    }),
  ],
};
