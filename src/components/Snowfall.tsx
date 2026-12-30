import { useEffect, useRef } from 'react';

type Flake = {
  x: number;
  y: number;
  r: number;
  speed: number;
  drift: number;
  phase: number;
  alpha: number;
  depth: number;
};

/**
 * Мягкий снег на фоне приложения (canvas за контентом, не перехватывает клики).
 * Останавливается при скрытой вкладке; при prefers-reduced-motion показывает
 * статичные снежинки без анимации. Цвет подстраивается под тему Telegram.
 */
export function Snowfall() {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const motionQuery = window.matchMedia('(prefers-reduced-motion: reduce)');
    const root = document.documentElement;
    let width = 0;
    let height = 0;
    let dpr = 1;
    let flakes: Flake[] = [];
    let raf = 0;
    let last = 0;
    let running = false;
    let dark = root.dataset.telegramColorScheme === 'dark';

    const makeFlakes = () => {
      const count = Math.max(22, Math.min(64, Math.round((width * height) / 16000)));
      flakes = Array.from({ length: count }, () => {
        const depth = 0.35 + Math.random() * 0.65;
        return {
          x: Math.random() * width,
          y: Math.random() * height,
          r: 0.9 + depth * 2.6,
          speed: 14 + depth * 46,
          drift: 6 + Math.random() * 14,
          phase: Math.random() * Math.PI * 2,
          alpha: 0.22 + depth * 0.5,
          depth,
        };
      });
    };

    const draw = (dt: number) => {
      ctx.clearRect(0, 0, width, height);
      const now = performance.now();
      for (const flake of flakes) {
        if (!motionQuery.matches) {
          flake.y += flake.speed * dt;
          flake.x += Math.sin(now / 1700 + flake.phase) * flake.drift * dt * 0.7;
          if (flake.y - flake.r > height) {
            flake.y = -flake.r;
            flake.x = Math.random() * width;
          }
          if (flake.x < -12) flake.x = width + 12;
          else if (flake.x > width + 12) flake.x = -12;
        }
        const tint = dark ? '255, 255, 255' : '96, 156, 216';
        ctx.beginPath();
        ctx.fillStyle = `rgba(${tint}, ${flake.alpha})`;
        ctx.arc(flake.x, flake.y, flake.r, 0, Math.PI * 2);
        ctx.fill();
      }
    };

    const loop = (time: number) => {
      if (!running) return;
      const delta = last > 0 ? Math.min(0.05, Math.max(0, (time - last) / 1000)) : 0.016;
      last = time;
      draw(delta);
      raf = window.requestAnimationFrame(loop);
    };

    const stop = () => {
      running = false;
      window.cancelAnimationFrame(raf);
    };

    const start = () => {
      if (motionQuery.matches) {
        stop();
        draw(0);
        return;
      }
      if (document.visibilityState !== 'visible' || running) return;
      running = true;
      last = 0;
      raf = window.requestAnimationFrame(loop);
    };

    const resize = () => {
      width = window.innerWidth;
      height = window.innerHeight;
      dpr = Math.min(2, window.devicePixelRatio || 1);
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      canvas.style.width = `${width}px`;
      canvas.style.height = `${height}px`;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      makeFlakes();
      if (!running) draw(0);
    };

    const onVisibility = () => {
      if (document.visibilityState === 'visible') start();
      else stop();
    };
    const onMotionChange = () => {
      stop();
      start();
    };

    const observer = new MutationObserver(() => {
      dark = root.dataset.telegramColorScheme === 'dark';
      if (!running) draw(0);
    });
    observer.observe(root, { attributes: true, attributeFilter: ['data-telegram-color-scheme'] });

    window.addEventListener('resize', resize);
    document.addEventListener('visibilitychange', onVisibility);
    motionQuery.addEventListener?.('change', onMotionChange);

    resize();
    start();

    return () => {
      stop();
      observer.disconnect();
      window.removeEventListener('resize', resize);
      document.removeEventListener('visibilitychange', onVisibility);
      motionQuery.removeEventListener?.('change', onMotionChange);
    };
  }, []);

  return <canvas ref={canvasRef} className="snowfall" aria-hidden="true" />;
}
