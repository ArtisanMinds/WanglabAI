/* Adapt the vendor's native Fonts collection and ComboBoxFonts. Rendering
 * keeps the full SDK font catalog; these are only the user-facing choices. */
(function () {
    'use strict';
    var choices = [
        ['宋体', 'SimSun', 'Noto Serif CJK SC'],
        ['等线', 'DengXian', 'Noto Sans CJK SC'],
        ['等线 Light', 'DengXian Light', 'Noto Sans CJK SC'],
        ['黑体', 'SimHei', 'FandolHei'],
        ['微软雅黑', 'Microsoft YaHei', 'Noto Sans CJK SC'],
        ['微软雅黑 UI', 'Microsoft YaHei UI', 'Noto Sans CJK SC'],
        ['仿宋', 'FangSong', 'FandolFang R', 'FangSong_GB2312', '仿宋_GB2312'],
        ['楷体', 'KaiTi', 'FandolKai', 'KaiTi_GB2312', '楷体_GB2312'],
        ['Aptos', 'Aptos', 'Carlito'],
        ['Calibri', 'Calibri', 'Carlito'],
        ['Arial', 'Arial', 'Arial'],
        ['Times New Roman', 'Times New Roman', 'Times New Roman'],
        ['Cambria', 'Cambria', 'Caladea'],
        ['Garamond', 'Garamond', 'EB Garamond 12'],
        ['Cambria Math', 'Cambria Math', 'Asana Math']
    ];
    var choiceIds = Object.create(null);
    window.WanglabOfficeFonts = {
        apply: function (api, name) {
            // Reuse the native loader and completion path. Its default first-
            // load callback writes the physical fallback's name to OOXML;
            // retain the logical family chosen in this native font combo.
            var info = AscFonts.uS.eD(name);
            var loading = AscCommon.qK.qH(info, function (loaded) {
                api.asyncFontEndLoaded(Object.assign({}, loaded, {za: name}));
            }, api);
            if (!loading) api.put_TextPrFontName(name);
        },
        curate: function (fonts) {
            return choices.map(function (choice) {
                var source = fonts.find(function (font) {
                    return font.name === choice[0] || font.name === choice[1];
                }) || fonts.find(function (font) { return font.name === choice[2]; });
                if (!source) throw new Error('Missing configured Office font: ' + choice[1]);
                return Object.assign({}, source, {
                    id: choiceIds[choice[0]] || (choiceIds[choice[0]] = Common.UI.getId()),
                    name: choice[0],
                    label: choice[0] === choice[1] ? choice[0] : choice[0] + ' / ' + choice[1],
                    aliases: [choice[0], choice[1]].concat(choice.slice(3))
                });
            });
        },
        matches: function (font, query, exact) {
            return (font.aliases || [font.name]).some(function (name) {
                name = name.toLowerCase();
                return exact ? name === query : name.indexOf(query) === 0;
            });
        },
        render: function (combo) {
            combo.tiles = [];
            combo.store.each(function (font) {
                var row = document.getElementById(font.id);
                var link = row && row.querySelector('a.font-item');
                if (!link) return;
                link.textContent = font.get('label') || font.get('name');
                link.title = link.textContent;
                link.setAttribute('data-font-name', font.get('name'));
                link.style.fontFamily = 'Arial, "Noto Sans CJK SC", sans-serif';
                link.style.fontSize = '13px';
                link.style.lineHeight = '28px';
                link.style.paddingLeft = '8px';
                link.style.whiteSpace = 'nowrap';
            });
        }
    };
}());
