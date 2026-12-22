import { readFileSync, writeFileSync } from 'node:fs'
const names = 'box film clapperboard folder-open camera video settings-2 chevron-down download play pause skip-back step-back step-forward repeat volume-2 volume-x scan-line person-standing chevron-right chevrons-left rotate-ccw panels-top-left activity image file-video-2 file-plus-2 plus x check circle-alert info refresh-cw square expand move-3d mouse-pointer-2 scan-face monitor-play move-horizontal chart-no-axes-column frame axis-3d maximize-2 minimize-2 file-up save library circle-help'.split(' ')
const symbols = names.map(name => {
    const svg = readFileSync('node_modules/lucide-static/icons/' + name + '.svg', 'utf8')
    return '<symbol id="' + name + '" viewBox="0 0 24 24">' + svg.split('<svg')[1].split('>').slice(1).join('>').split('</svg>')[0] + '</symbol>'
})
writeFileSync('icons.svg', '<svg xmlns="http://www.w3.org/2000/svg"><!--' + readFileSync('node_modules/lucide-static/LICENSE', 'utf8') + '-->' + symbols.join('') + '</svg>')
