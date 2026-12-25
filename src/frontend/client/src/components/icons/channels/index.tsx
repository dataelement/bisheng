import * as React from "react";

export type ChannelIconProps = React.SVGProps<SVGSVGElement>;

export const ChannelNotebookOneIcon: React.FC<ChannelIconProps> = (props) => (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" {...props}>
    <g clipPath="url(#clip0_notebook)">
      <path d="M16 0H0V16H16V0Z" fill="white" fillOpacity="0.01" />
      <path d="M2.66699 1.99998C2.66699 1.63179 2.96547 1.33331 3.33366 1.33331H12.667C13.0352 1.33331 13.3337 1.63179 13.3337 1.99998V14C13.3337 14.3682 13.0352 14.6666 12.667 14.6666H3.33366C2.96547 14.6666 2.66699 14.3682 2.66699 14V1.99998Z" stroke="#818181" strokeWidth="1.33333" strokeLinejoin="round" />
      <path d="M5.33301 1.33331V14.6666" stroke="#818181" strokeWidth="1.33333" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M8 4H10.6667" stroke="#818181" strokeWidth="1.33333" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M8 6.66669H10.6667" stroke="#818181" strokeWidth="1.33333" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M3.33301 1.33331H7.33301" stroke="#818181" strokeWidth="1.33333" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M3.33301 14.6667H7.33301" stroke="#818181" strokeWidth="1.33333" strokeLinecap="round" strokeLinejoin="round" />
    </g>
    <defs>
      <clipPath id="clip0_notebook">
        <rect width="16" height="16" fill="white" />
      </clipPath>
    </defs>
  </svg>
);

export const ChannelRightSmallUpIcon: React.FC<ChannelIconProps> = (props) => (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" {...props}>
    <g clipPath="url(#clip0_right_up)">
      <path d="M16 0H0V16H16V0Z" fill="white" fillOpacity="0.01" />
      <path d="M5.3335 10.6667L11.0002 5" stroke="#335CFF" strokeWidth="1.33333" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M5 5H11V11" stroke="#335CFF" strokeWidth="1.33333" strokeLinecap="round" strokeLinejoin="round" />
    </g>
    <defs>
      <clipPath id="clip0_right_up">
        <rect width="16" height="16" fill="white" />
      </clipPath>
    </defs>
  </svg>
);

export const ChannelEditIcon: React.FC<ChannelIconProps> = (props) => (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" {...props}>
    <g clipPath="url(#clip0_edit)">
      <path d="M16 0H0V16H16V0Z" fill="white" fillOpacity="0.01" />
      <path d="M2.33334 14H14.3333" stroke="currentColor" strokeWidth="1.33333" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M3.66666 8.90663V11.3333H6.10572L13 4.43603L10.565 2L3.66666 8.90663Z" stroke="currentColor" strokeWidth="1.33333" strokeLinejoin="round" />
    </g>
    <defs>
      <clipPath id="clip0_edit">
        <rect width="16" height="16" fill="white" />
      </clipPath>
    </defs>
  </svg>
);

export const ChannelMinusIcon: React.FC<React.ImgHTMLAttributes<HTMLImageElement>> = (props) => (
  <img
    src={`${__APP_ENV__.BASE_URL}/assets/channel/minus.svg`}
    alt=""
    draggable={false}
    {...props}
  />
);

export const ChannelClearIcon: React.FC<ChannelIconProps> = (props) => (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg" {...props}>
    <g clipPath="url(#clip0_clear)">
      <path d="M16 0H0V16H16V0Z" fill="white" fillOpacity="0.01" />
      <path fillRule="evenodd" clipRule="evenodd" d="M6.66663 1.97144H9.33329V4.63812H14.3333V7.30478H1.66663V4.63812H6.66663V1.97144Z" stroke="#818181" strokeWidth="1.25" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M2.66663 13.3333H13.3333V7.33325H2.66663V13.3333Z" stroke="#818181" strokeWidth="1.25" strokeLinejoin="round" />
      <path d="M5.33337 13.2992V11.3047" stroke="#818181" strokeWidth="1.25" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M8 13.2991V11.2991" stroke="#818181" strokeWidth="1.25" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M10.6666 13.2992V11.3047" stroke="#818181" strokeWidth="1.25" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M4 13.3333H12" stroke="#818181" strokeWidth="1.25" strokeLinecap="round" strokeLinejoin="round" />
    </g>
    <defs>
      <clipPath id="clip0_clear">
        <rect width="16" height="16" fill="white" />
      </clipPath>
    </defs>
  </svg>
);


