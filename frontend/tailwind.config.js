// Токены дизайн-системы из §11 ТЗ. Те же цвета объявлены переменными в
// core/static/core/site.css: меняешь здесь — меняй и там.
//
// Стили собирает Dockerfile. В готовый файл попадают только классы, которые
// Tailwind нашёл в файлах из content целым словом: склеивать имя класса из
// кусков («text-» + цвет) нельзя.
module.exports = {
  content: [
    "./templates/**/*.html",
    "./core/forms.py",
    "./core/static/core/*.js",
  ],
  theme: {
    extend: {
      colors: {
        paper: '#F1F4FB',
        grid: '#D3DAEB',
        ink: '#12172B',
        'ink-soft': '#525B77',
        pen: '#C4301A',
        surface: '#FFFFFF',
        blue: { DEFAULT: '#1F3FC4', deep: '#18329E' },
        sky: '#DDE5FF',
        sun: '#FFC52E',
        red: '#E8452C',
      },
      fontFamily: {
        head: ['Geologica', 'system-ui', 'sans-serif'],
        body: ['Geologica', 'system-ui', 'sans-serif'],
      },
      fontSize: {
        // Шкала 48 / 32 / 24 / 18 / 16 / 14
        'd1': ['48px', { lineHeight: '1.1', letterSpacing: '-0.02em' }],
        'd2': ['32px', { lineHeight: '1.15', letterSpacing: '-0.015em' }],
        'd3': ['24px', { lineHeight: '1.25', letterSpacing: '-0.01em' }],
        'lead': ['18px', { lineHeight: '1.55' }],
        'base': ['16px', { lineHeight: '1.6' }],
        'small': ['14px', { lineHeight: '1.5' }],
      },
      borderRadius: {
        'ctl': '8px',
        'card': '14px',
      },
      maxWidth: {
        'measure': '70ch',
      },
    },
  },
};
