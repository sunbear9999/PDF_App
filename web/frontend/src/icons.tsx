// The same Lucide drawings as the desktop app (assets/icons/lucide), so no emoji font is needed.
import books from'../../../assets/icons/lucide/file-text.svg?raw';import pencil from'../../../assets/icons/lucide/pencil.svg?raw';
import board from'../../../assets/icons/lucide/layout-dashboard.svg?raw';import research from'../../../assets/icons/lucide/microscope.svg?raw';
import tools from'../../../assets/icons/lucide/wrench.svg?raw';import film from'../../../assets/icons/lucide/film.svg?raw';
import plug from'../../../assets/icons/lucide/plug.svg?raw';
const DRAWINGS={documents:books,notes:pencil,workspace:board,research,tools,video:film,empty:plug};
export type IconName=keyof typeof DRAWINGS;
export function Icon({name}:{name:IconName}){return <i className="icon" aria-hidden="true" dangerouslySetInnerHTML={{__html:DRAWINGS[name]}}/>}
