// Caminho A: ring buffer dentro do AudioWorklet.
//
// A posição de leitura anda sempre no ritmo do relógio, mesmo quando falta áudio. Se o Wi-Fi
// trava, toca silêncio e, quando os blocos atrasados chegam, a parte que já passou é pulada.
// Assim a latência não muda depois de um travamento e a sincronia com a imagem se mantém.

const MAX_AJUSTE = 0.005;    // correção de deriva de até ±0,5 %: inaudível
const GANHO = 0.01;          // erro de 50 % no buffer → ajuste máximo
const AQUECIMENTO_S = 0.5;   // logo após começar, corta rajadas acima de alvo + 15 ms
const LIMITE_AQUEC_S = 0.015;
const EXCESSO_S = 0.15;      // acima de alvo + 150 ms, ressincroniza
const DEFICIT_S = 1.0;       // mais de 1 s sem áudio (tela bloqueada, aba em segundo plano): recomeça

class EcoaProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.cap = 96000 * 2; // 2 s mesmo a 96 kHz
    this.L = new Float32Array(this.cap);
    this.R = new Float32Array(this.cap);
    this.escrito = 0;     // amostras escritas (posição absoluta)
    this.leitura = 0;     // posição de leitura absoluta (fracionária)
    this.tocando = false;
    this.srcRate = sampleRate;
    this.base = 1;        // taxa da fonte / taxa do contexto
    this.alvo = 0.04 * sampleRate;
    this.medio = 0;
    this.taxa = 1;
    this.aquecimento = 0;
    this.faltas = 0;      // amostras tocadas como silêncio por falta de dados
    this.ressinc = 0;
    this.quantums = 0;
    this.port.onmessage = (e) => {
      const d = e.data;
      if (d instanceof ArrayBuffer) this.escrever(d);
      else if (d.type === 'config') {
        this.srcRate = d.srcRate;
        this.base = d.srcRate / sampleRate;
        this.alvo = (d.alvoMs / 1000) * d.srcRate;
      }
    };
  }

  escrever(buf) {
    const pcm = new Int16Array(buf, 12);
    const n = pcm.length >> 1;
    for (let i = 0; i < n; i++) {
      const j = (this.escrito + i) % this.cap;
      this.L[j] = pcm[2 * i] / 32768;
      this.R[j] = pcm[2 * i + 1] / 32768;
    }
    this.escrito += n;
  }

  ressincronizar() {
    this.tocando = false;
    this.leitura = this.escrito;
    this.ressinc++;
  }

  process(_entradas, saidas) {
    const out = saidas[0];
    const oL = out[0];
    const oR = out[1] || out[0];
    const n = oL.length;

    if (!this.tocando) {
      if (this.escrito - this.leitura < this.alvo) {
        for (const canal of out) canal.fill(0);
        this.relatar();
        return true;
      }
      this.leitura = this.escrito - this.alvo;
      this.medio = this.alvo;
      this.tocando = true;
      this.aquecimento = Math.ceil((AQUECIMENTO_S * sampleRate) / n);
    }

    let disp = this.escrito - this.leitura;
    const limite = this.aquecimento > 0 ? LIMITE_AQUEC_S : EXCESSO_S;
    if (this.aquecimento > 0) this.aquecimento--;
    if (disp > this.alvo + limite * this.srcRate) {
      this.leitura = this.escrito - this.alvo;
      disp = this.alvo;
      this.medio = disp;
      if (limite === EXCESSO_S) this.ressinc++;
    } else if (disp < -DEFICIT_S * this.srcRate) {
      this.ressincronizar();
      for (const canal of out) canal.fill(0);
      this.relatar();
      return true;
    }

    if (disp > 0) {
      this.medio = this.medio * 0.999 + disp * 0.001; // média de ~3 s
      const erro = (this.medio - this.alvo) / this.alvo;
      this.taxa = 1 + Math.max(-MAX_AJUSTE, Math.min(MAX_AJUSTE, erro * GANHO));
    }
    const passo = this.base * this.taxa;

    let pos = this.leitura;
    const minimo = this.escrito - this.cap + 2;
    for (let i = 0; i < n; i++) {
      const i0 = Math.floor(pos);
      if (i0 + 1 < this.escrito && i0 >= minimo) {
        const f = pos - i0;
        const a = i0 % this.cap;
        const b = (i0 + 1) % this.cap;
        oL[i] = this.L[a] + (this.L[b] - this.L[a]) * f;
        oR[i] = this.R[a] + (this.R[b] - this.R[a]) * f;
      } else {
        oL[i] = 0;
        oR[i] = 0;
        this.faltas++;
      }
      pos += passo;
    }
    this.leitura = pos;
    this.relatar();
    return true;
  }

  relatar() {
    if (++this.quantums % 32 !== 0) return;
    this.port.postMessage({
      bufferMs: ((this.escrito - this.leitura) / this.srcRate) * 1000,
      taxa: this.taxa,
      faltaMs: (this.faltas / sampleRate) * 1000,
      ressinc: this.ressinc,
    });
  }
}

registerProcessor('ecoa', EcoaProcessor);
