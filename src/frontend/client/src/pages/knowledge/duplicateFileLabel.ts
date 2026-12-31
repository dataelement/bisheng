// Some legacy ZIP entries were unpacked as CP437 despite containing UTF-8.
// Browsers have no CP437 TextDecoder. Map its high half back to the original bytes.
const cp437High =
    "ÇüéâäàåçêëèïîìÄÅÉæÆôöòûùÿÖÜ¢£¥₧ƒáíóúñÑªº¿⌐¬½¼¡«»░▒▓│┤╡╢╖╕╣║╗╝╜╛┐" +
    "└┴┬├─┼╞╟╚╔╩╦╠═╬╧╨╤╥╙╘╒╓╫╪┘┌█▄▌▐▀αßΓπΣσµτΦΘΩδ∞φε∩≡±≥≤⌠⌡÷≈°∙·√ⁿ²■\u00a0";

function readableName(name: string): string {
    const bytes: number[] = [];
    for (const char of name) {
        const code = char.charCodeAt(0);
        if (code < 128) {
            bytes.push(code);
            continue;
        }
        const index = cp437High.indexOf(char);
        if (index < 0) return name;
        bytes.push(128 + index);
    }
    try {
        const decoded = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(Uint8Array.from(bytes));
        return /\p{Script=Han}/u.test(decoded) && !/[\u0080-\u009f\u202a-\u202e\u2066-\u2069]/u.test(decoded)
            ? decoded : name;
    } catch {
        return name;
    }
}

export function duplicateFileLabel(storedName: string) {
    const name = readableName(storedName);
    const dot = name.lastIndexOf(".");
    const base = Array.from(dot > 0 ? name.slice(0, dot) : name);
    const extension = dot > 0 ? name.slice(dot) : "";
    return {
        label: base.length > 10 ? base.slice(0, 10).join("") + "...." + extension : name,
        title: name === storedName ? name : name + "\n" + storedName,
    };
}
