# ربط وكلاء التداول بمنصة Freqtrade (تداول وهمي فقط)

**Freqtrade** (github.com/freqtrade/freqtrade) أشهر برنامج مفتوح المصدر لروبوتات العملات الرقمية.
ما تحققت منه فعلاً في الشيفرة وقت الربط (وليس من الدعاية):
- رخصة GPL-3.0، وآخر تعديل على المستودع قبل يوم من الفحص (2026-12-23)، وأكثر من 100 ملف اختبارات.
- فيه **تداول وهمي (dry-run)** واختبار تاريخي، ويدعم Binance.
- فيه فاحصان للأخطاء المنهجية: **lookahead-analysis** (هل الاستراتيجية تنظر إلى المستقبل؟) و**recursive-analysis**.
- **لا أستطيع إثبات "نجاحه في النتائج":** أي أرباح تُنسب لأي بوت هي كلام أصحابها. تقول وثائق Freqtrade نفسها: ابدأ بالتداول الوهمي ولا تخاطر بمال تخاف خسارته.

## ما ربطناه
`user_data/strategies/TeamTrendStrategy.py` يطبق **قواعد فريقنا نفسها** (اتجاه، زخم، تقلب، سيولة، تأكيد BTC، حجم الصفقة بالمخاطرة، وقف ATR متحرك، حماية الربح) داخل Freqtrade، فنستفيد من محرك اختباره ووضع التداول الوهمي فيه.
تتحقق الاختبارات من أن مؤشراتنا فيه تطابق `binance_team/agents.py` (ملف `tests/test_freqtrade_strategy.py`).

## ما اختبرته هنا (في بيئة السحابة، ببيانات **مولّدة وليست حقيقية**)
- الاستراتيجية تُحمَّل وتعمل في Freqtrade 2026.11 بلا أخطاء.
- **lookahead-analysis: لا يوجد تحيّز للمستقبل (no bias detected).**
- recursive-analysis: فروق صغيرة في المؤشرات الأسية (EMA) عند تغيير عدد الشموع الابتدائية وتتلاشى عند 260 شمعة (وهو `startup_candle_count`).
- الأرقام التي ظهرت (ربح +437%) **لا قيمة لها**: بيانات عشوائية. لم نجرّب بعد على بيانات Binance الحقيقية داخل Freqtrade.

## التشغيل (يحتاج Python 3.11-3.13 أو Docker. لا أنصح به إن لم تكن مرتاحاً مع الأوامر)
```bash
pip install -r requirements-freqtrade.txt          # الإصدار مثبّت 2026.11
cd freqtrade_team
freqtrade download-data -c config.json --userdir . --timeframes 1d --days 2200
freqtrade backtesting  -c config.json --userdir . --strategy TeamTrendStrategy
freqtrade lookahead-analysis -c config.json --userdir . --strategy TeamTrendStrategy
freqtrade trade -c config.json --userdir . --strategy TeamTrendStrategy     # تداول وهمي
```
- **لا تغيّر `dry_run` إلى false.** ولا تضع مفاتيح API في `config.json`.
- على ويندوز: Freqtrade أصعب تثبيتاً من أوامرنا الأخرى (اعتمادياته كثيرة). الأسهل Docker أو WSL. وملفات `.bat` الحالية تبقى الطريق الأبسط لك.
- إن كان `api.binance.com` محظوراً في بلدك (خطأ 451)، فاضبط `ccxt_config` ليستخدم `data-api.binance.vision` (انظر ملف `config.json`).

## ملاحظة قانونية
Freqtrade برنامج GPL-3.0. ملف الاستراتيجية يستورد منه، لذا إن نشرتَ المشروع علناً فالتزم بشروط GPL.
