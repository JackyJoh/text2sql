// Copies our Python code into the extension, so it's inside the packaged file. `npm run package`
// runs this. The copy is not committed, and F5 doesn't use it: that runs the code in python/.
import { cpSync, rmSync } from 'node:fs';

const from = '../../python';
rmSync('python', { recursive: true, force: true });
cpSync(`${from}/src/text2sql`, 'python/src/text2sql', { recursive: true, filter: (file) => !file.includes('__pycache__') });
cpSync(`${from}/requirements.txt`, 'python/requirements.txt');
