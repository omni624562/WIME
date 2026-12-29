$(function () {
    var chewingConfig = {},
        symbolsChanged = false,
        swkbChanged = false,
        DEBUG = false,
        CONFIG_URL = "/config",
        VERSION_URL = "/version.txt",
        KEEP_ALIVE_URL = "/keep_alive",
        // 與 config_tool.py 的 SYMBOLS_MAX_LINE_BYTES 相同
        SYMBOLS_MAX_LINE_BYTES = 16384;

    function utf8ByteLength(text) {
        return new TextEncoder().encode(text).length;
    }

    // 使用者看到的符號個數：一個表情符號可能由好幾個字碼組成
    function countSymbols(text) {
        if (typeof Intl !== "undefined" && Intl.Segmenter) {
            return Array.from(new Intl.Segmenter().segment(text)).length;
        }
        return Array.from(text).length;
    }

    if (DEBUG) {
        // load data from text file for testing or developing
        CONFIG_URL = "debug" + CONFIG_URL;
        VERSION_URL = "debug" + VERSION_URL;
        KEEP_ALIVE_URL = "debug" + KEEP_ALIVE_URL;
    }

    // 設定工具伺服器回應失敗時的說明。403 = 工作階段已失效（在別處重新開了設定、
    // 或伺服器已重啟換了 token）；0 = 連不到伺服器（已結束）。
    function serverErrorMessage(xhr, action) {
        var status = xhr ? xhr.status : 0;
        if (status === 403) {
            return action + "失敗：設定工具的工作階段已失效。\n請關閉此頁，再從輸入法的「設定」重新開啟。";
        }
        if (!status) {
            return action + "失敗：無法連線到設定工具（可能已關閉）。\n請關閉此頁，再從輸入法的「設定」重新開啟。";
        }
        return action + "失敗（HTTP " + status + "）。\n請關閉此頁後重新開啟設定再試一次。";
    }

    function loadConfig() {
        $.get(
            CONFIG_URL,
            function (data, status) {
                chewingConfig = data.config;
                applyCandidateDefaults();
                $("#symbols").val(data.symbols);
                $("#ez_symbols").val(data.swkb);
                initializeUI();
                // 填值完成後才開始追蹤「未儲存」，避免初始化觸發的 change 被誤判為使用者變更。
                setTimeout(function () { chewingConfigReady = true; }, 0);
            },
            "json"
        ).fail(function (xhr) {
            // 載入失敗時欄位全是空的，放一條固定橫幅說明原因，而不是留一頁空白
            $("<div>", { id: "configLoadError", role: "alert" })
                .css({ position: "fixed", top: 0, left: 0, right: 0, zIndex: 10000, padding: "12px 16px",
                       background: "#b42318", color: "#fff", fontWeight: "bold", textAlign: "center",
                       whiteSpace: "pre-line" })
                .text(serverErrorMessage(xhr, "載入設定"))
                .prependTo("body");
        });
    }

    function applyCandidateDefaults() {
        // 舊版的「使用新版候選窗 UI」開關已移除，一律使用新版候選窗
        delete chewingConfig.candidateModernStyle;
        // 舊版候選窗的每列字數 (candPerRow) 已沒有作用，新版只看 candidatePerRow；存檔時不再寫回
        delete chewingConfig.candPerRow;
        // 「提示強度行為」對新酷音沒有作用（訊息都在確認後才出現），已從頁面移除
        delete chewingConfig.candidateMessageBehavior;
        if (typeof chewingConfig.candidateStableWidth === "undefined") {
            chewingConfig.candidateStableWidth = true;
        }
        if (typeof chewingConfig.candidateMinWidth === "undefined" || chewingConfig.candidateMinWidth < 160) {
            chewingConfig.candidateMinWidth = 286;
        }
        if (typeof chewingConfig.candidateWrapToMaxWidth === "undefined") {
            chewingConfig.candidateWrapToMaxWidth = true;
        }
        // 與大易/酷倉設定頁相同的預設值（300 在 100% 縮放下放不下一列 6 個 12pt 候選字）
        if (typeof chewingConfig.candidateMaxWidth === "undefined" || chewingConfig.candidateMaxWidth < 220) {
            chewingConfig.candidateMaxWidth = 340;
        }
        // 別名（大小寫/空白不同、舊分支的命名、舊的 dark/light）對回正式名稱；
        // 被移除的主題退回 System（跟隨系統）
        chewingConfig.candidateTheme = canonicalCandidateThemeName(chewingConfig.candidateTheme);
        // 選字符樣式只提供 Word First，一律固定為 word-first
        chewingConfig.candidateKeyStyle = "word-first";
        if (typeof chewingConfig.candidateMessageStyle === "undefined") {
            chewingConfig.candidateMessageStyle = "badge";
        }
        // candidateKeyStyle 已固定為 word-first，無需驗證清單
        var validCandidateMessageStyles = {
            badge: true,
            bar: true,
            dot: true
        };
        if (!validCandidateMessageStyles[chewingConfig.candidateMessageStyle]) {
            chewingConfig.candidateMessageStyle = "badge";
        }
        if (typeof chewingConfig.candidatePerRow === "undefined") {
            chewingConfig.candidatePerRow = 6;
        }
        if (typeof chewingConfig.candidateEdgeAvoidance === "undefined") {
            chewingConfig.candidateEdgeAvoidance = true;
        }
        if (typeof chewingConfig.candidatePositionMode === "undefined") {
            chewingConfig.candidatePositionMode = 0;
        }
        if (typeof chewingConfig.candidateOpacity === "undefined" ||
            chewingConfig.candidateOpacity < 30 || chewingConfig.candidateOpacity > 100) {
            chewingConfig.candidateOpacity = 100;
        }
    }

    function bindTabsFallback() {
        $('.nav-tabs a[data-toggle="tab"]').on("click", function (event) {
            var target = $(this).attr("href");
            if (!target || target.charAt(0) !== "#") {
                return;
            }

            event.preventDefault();
            event.stopImmediatePropagation();

            var nav = $(this).closest(".nav-tabs");
            nav.find(".nav-link").removeClass("active").attr("aria-selected", "false");
            $(this).addClass("active").attr("aria-selected", "true");

            $(".tab-content .tab-pane").removeClass("active show in");
            $(target).addClass("active show in");
        });
    }

    function installNativeTabsFallback() {
        var links = document.querySelectorAll(".nav-tabs a[data-toggle='tab']");
        for (var i = 0; i < links.length; ++i) {
            links[i].onclick = function (event) {
                event = event || window.event;
                var target = this.getAttribute("href");
                if (!target || target.charAt(0) !== "#") {
                    return true;
                }

                if (event.preventDefault) {
                    event.preventDefault();
                }
                event.returnValue = false;
                event.cancelBubble = true;
                if (event.stopPropagation) {
                    event.stopPropagation();
                }

                var navLinks = document.querySelectorAll(".nav-tabs .nav-link");
                for (var navIndex = 0; navIndex < navLinks.length; ++navIndex) {
                    navLinks[navIndex].className = navLinks[navIndex].className.replace(/\s*active/g, "");
                    navLinks[navIndex].setAttribute("aria-selected", "false");
                }

                this.className += this.className.indexOf("active") === -1 ? " active" : "";
                this.setAttribute("aria-selected", "true");

                var panes = document.querySelectorAll(".tab-content .tab-pane");
                for (var paneIndex = 0; paneIndex < panes.length; ++paneIndex) {
                    panes[paneIndex].className = panes[paneIndex].className
                        .replace(/\s*active/g, "")
                        .replace(/\s*show/g, "")
                        .replace(/\s*in/g, "");
                }

                var pane = document.getElementById(target.substr(1));
                if (pane) {
                    pane.className += " active show in";
                }

                return false;
            }
        }
    }

    // 候選窗外觀資料（themeNames / palette / 樣式 options / classNames）已抽至
    // js/candidate_appearance.js（重構 A），於本檔前先行載入。

    function getCandidatePreviewSample() {
        var selKeys = $("#selKeyType option:selected").text() || "1234567890";
        return {
            name: "新酷音",
            root: "ㄅ",
            candidates: ["班", "般", "搬", "斑", "伴", "辦", "半", "板", "版", "頒"],
            selKeys: selKeys
        };
    }

    // 色彩工具（hexToRgb / blendHex / colorLuma / colorContrastHex /
    // readableTextOnHex）已抽至 js/candidate_appearance.js（重構 A）。

    function applyCandidatePreviewTheme(preview, theme) {
        var selectedBg = blendHex(theme[0], theme[6], 28);
        var selectedFg = readableTextOnHex(selectedBg, theme[8], theme[3]);
        var selectedBorder = colorContrastHex(selectedBg, theme[7]) >= 38 ? blendHex(theme[7], selectedBg, 28) : blendHex(selectedFg, selectedBg, 40);
        preview.css({
            "background-color": theme[0],
            "border-color": theme[1],
            "border-radius": "6px",
            color: theme[3]
        });
        preview.find(".candidate-preview-header").css("border-bottom-color", theme[2]);
        preview.find(".candidate-preview-name, .candidate-preview-page").css("color", theme[4]);
        preview.find(".candidate-preview-root").css("color", theme[5]);
        preview.find(".candidate-preview-key").css("color", theme[9]);
        preview.find(".candidate-preview-word").css("color", theme[3]);
        preview.find(".candidate-preview-item.active").css({
            "background-color": selectedBg,
            "border-color": selectedBorder,
            "border-radius": "6px",
            color: selectedFg
        });
        preview.find(".candidate-preview-item.active .candidate-preview-key, .candidate-preview-item.active .candidate-preview-word").css("color", selectedFg);
    }

    function applyCandidatePreviewKeyStyle(preview, keyStyle) {
        keyStyle = keyStyle || $("#candidateKeyStyle").val() || chewingConfig.candidateKeyStyle || "word-first";
        preview
            .removeClass(candidateKeyStyleClassNames.join(" "))
            .addClass("key-style-" + keyStyle);
    }

    function fillCandidatePreviewItems(preview, sample) {
        var count = parseInt($("#candidatePerRow").val(), 10) || 4;
        count = Math.max(1, Math.min(count, 10));
        var selKeys = sample.selKeys || "1234567890";
        var body = preview.find(".candidate-preview-body");
        body.empty();

        for (var i = 0; i < count; ++i) {
            var item = $("<span>").addClass("candidate-preview-item");
            if (i === 0) {
                item.addClass("active");
            }
            item.append($("<span>").addClass("candidate-preview-key").text(selKeys.charAt(i % selKeys.length)));
            item.append($("<span>").addClass("candidate-preview-word").text(sample.candidates[i % sample.candidates.length]));
            body.append(item);
        }
    }

    function candidatePreviewFontSize() {
        var fontSize = parseInt($("#fontSize").val(), 10) || 12;
        return Math.max(6, Math.min(fontSize, 48));
    }

    function createCandidatePreview(sample, keyStyle) {
        var preview = $("<div>").addClass("candidate-preview");
        var header = $("<div>").addClass("candidate-preview-header");
        header.append($("<span>").addClass("candidate-preview-name").text(sample.name));
        header.append($("<span>").addClass("candidate-preview-root").text(sample.root));
        header.append($("<span>").addClass("candidate-preview-page").text("1/1"));
        preview.append(header);
        preview.append($("<div>").addClass("candidate-preview-body"));
        fillCandidatePreviewItems(preview, sample);
        applyCandidatePreviewKeyStyle(preview, keyStyle);
        return preview;
    }

    function applyCandidatePreviewMessageTheme(preview, theme) {
        var accent = theme[7];
        var messageBg = colorLuma(theme[0]) > 165 ? blendHex(theme[0], accent, 8) : blendHex(theme[0], accent, 13);
        var messageText = colorLuma(theme[0]) > 165 ? "#7a430d" : blendHex(theme[3], accent, 38);
        var badgeText = colorLuma(accent) > 150 ? "#1b1c20" : "#ffffff";
        preview.css({
            "--candidate-message-accent": accent,
            "--candidate-message-bg": messageBg,
            "--candidate-message-text": messageText,
            "--candidate-message-badge-text": badgeText
        });
    }

    function createCandidateMessagePreview(sample, messageStyle) {
        var preview = $("<div>").addClass("candidate-preview candidate-message-preview message-style-" + messageStyle);
        var header = $("<div>").addClass("candidate-preview-header");
        header.append($("<span>").addClass("candidate-preview-name").text(sample.name));
        header.append($("<span>").addClass("candidate-preview-root").text(sample.root + sample.root + sample.root));
        preview.append(header);

        var body = $("<div>").addClass("candidate-preview-body candidate-preview-message-body");
        var row = $("<div>").addClass("candidate-preview-message-row");
        if (messageStyle === "badge") {
            row.append($("<span>").addClass("candidate-preview-message-badge").text("!"));
        }
        else if (messageStyle === "dot") {
            row.append($("<span>").addClass("candidate-preview-message-dot"));
        }
        // 新酷音真的會顯示的訊息（Ctrl+數字加入詞彙後）；以前是只有大易/酷倉才有的「查無組字」
        row.append($("<span>").addClass("candidate-preview-message-text").text("加入：你好"));
        body.append(row);
        preview.append(body);
        return preview;
    }

    function renderCandidateThemeGallery() {
        var grid = $("#candidateThemeGrid");
        if (!grid.length) {
            return;
        }

        var sample = getCandidatePreviewSample();
        grid.empty();
        for (var i = 0; i < candidateThemeNames.length; ++i) {
            var themeName = candidateThemeNames[i];
            var card = $("<button>").attr("type", "button").addClass("candidate-theme-card").data("theme", themeName);
            var header = $("<div>").addClass("candidate-theme-card-header");
            header.append($("<span>").addClass("candidate-theme-card-name").text(candidateThemeLabel(themeName)));
            header.append($("<span>").addClass("candidate-theme-card-state"));
            card.append(header);
            card.append(createCandidatePreview(sample));
            grid.append(card);
        }
    }

    function renderCandidateKeyStyleGallery() {
        var grid = $("#candidateKeyStyleGrid");
        if (!grid.length) {
            return;
        }

        var sample = getCandidatePreviewSample();
        grid.empty();
        $.each(candidateKeyStyleOptions, function (styleValue, styleName) {
            var card = $("<button>").attr("type", "button").addClass("candidate-style-card").data("style", styleValue);
            var header = $("<div>").addClass("candidate-style-card-header");
            header.append($("<span>").addClass("candidate-style-card-name").text(styleName));
            header.append($("<span>").addClass("candidate-style-card-state"));
            card.append(header);
            card.append(createCandidatePreview(sample, styleValue));
            grid.append(card);
        });
    }

    function renderCandidateMessageStyleGallery() {
        var grid = $("#candidateMessageStyleGrid");
        if (!grid.length) {
            return;
        }

        var sample = getCandidatePreviewSample();
        grid.empty();
        $.each(candidateMessageStyleOptions, function (styleValue, styleName) {
            var card = $("<button>").attr("type", "button").addClass("candidate-style-card candidate-message-style-card").data("style", styleValue);
            var header = $("<div>").addClass("candidate-style-card-header");
            header.append($("<span>").addClass("candidate-style-card-name").text(styleName));
            header.append($("<span>").addClass("candidate-style-card-state"));
            card.append(header);
            card.append(createCandidateMessagePreview(sample, styleValue));
            grid.append(card);
        });
    }

    function updateCandidateThemeGallery() {
        var grid = $("#candidateThemeGrid");
        if (!grid.length) {
            return;
        }

        var selectedTheme = $("#candidateTheme").val() || "System";
        var stableWidth = $("#candidateStableWidth").prop("checked");
        var wrapToMaxWidth = $("#candidateWrapToMaxWidth").prop("checked");
        var selectedStyle = $("#candidateKeyStyle").val() || "word-first";
        var sample = getCandidatePreviewSample();
        $("#candidateMinWidth").prop("disabled", !stableWidth);
        $("#candidateMaxWidth").prop("disabled", !wrapToMaxWidth);
        $("#candidateThemeCurrent").text(selectedTheme);

        grid.find(".candidate-theme-card").each(function () {
            var card = $(this);
            var themeName = card.data("theme");
            var selected = themeName === selectedTheme;
            var preview = card.find(".candidate-preview");
            card.toggleClass("selected", selected);
            preview.toggleClass("wrap", wrapToMaxWidth);
            preview.css("font-size", candidatePreviewFontSize() + "pt");
            card.find(".candidate-theme-card-state").text(selected ? "已選" : "");
            preview.find(".candidate-preview-name").text(sample.name);
            preview.find(".candidate-preview-root").text(sample.root);
            fillCandidatePreviewItems(preview, sample);
            applyCandidatePreviewKeyStyle(preview, selectedStyle);
            applyCandidatePreviewTheme(preview, candidateThemePalette[themeName] || candidateThemePalette["Graphite"]);
        });
    }

    function updateCandidateKeyStyleGallery() {
        var grid = $("#candidateKeyStyleGrid");
        if (!grid.length) {
            return;
        }

        var selectedStyle = $("#candidateKeyStyle").val() || "word-first";
        var selectedTheme = $("#candidateTheme").val() || "System";
        var wrapToMaxWidth = $("#candidateWrapToMaxWidth").prop("checked");
        var sample = getCandidatePreviewSample();
        $("#candidateKeyStyleCurrent").text(candidateKeyStyleOptions[selectedStyle] || "");

        grid.find(".candidate-style-card").each(function () {
            var card = $(this);
            var styleValue = card.data("style");
            var selected = styleValue === selectedStyle;
            var preview = card.find(".candidate-preview");
            card.toggleClass("selected", selected);
            preview.toggleClass("wrap", wrapToMaxWidth);
            preview.css("font-size", candidatePreviewFontSize() + "pt");
            card.find(".candidate-style-card-state").text(selected ? "已選" : "");
            preview.find(".candidate-preview-name").text(sample.name);
            preview.find(".candidate-preview-root").text(sample.root);
            fillCandidatePreviewItems(preview, sample);
            applyCandidatePreviewKeyStyle(preview, styleValue);
            applyCandidatePreviewTheme(preview, candidateThemePalette[selectedTheme] || candidateThemePalette["Graphite"]);
        });
    }

    function updateCandidateMessageStyleGallery() {
        var grid = $("#candidateMessageStyleGrid");
        if (!grid.length) {
            return;
        }

        var selectedStyle = $("#candidateMessageStyle").val() || "badge";
        var selectedTheme = $("#candidateTheme").val() || "System";
        var sample = getCandidatePreviewSample();
        $("#candidateMessageStyleCurrent").text(candidateMessageStyleOptions[selectedStyle] || "");

        grid.find(".candidate-message-style-card").each(function () {
            var card = $(this);
            var styleValue = card.data("style");
            var selected = styleValue === selectedStyle;
            var preview = card.find(".candidate-preview");
            card.toggleClass("selected", selected);
            preview.css("font-size", candidatePreviewFontSize() + "pt");
            card.find(".candidate-style-card-state").text(selected ? "已選" : "");
            preview.find(".candidate-preview-name").text(sample.name);
            preview.find(".candidate-preview-root").text(sample.root + sample.root + sample.root);
            applyCandidatePreviewTheme(preview, candidateThemePalette[selectedTheme] || candidateThemePalette["Graphite"]);
            applyCandidatePreviewMessageTheme(preview, candidateThemePalette[selectedTheme] || candidateThemePalette["Graphite"]);
        });
    }

    function updateCandidateAppearanceGalleries() {
        updateCandidateThemeGallery();
        updateCandidateKeyStyleGallery();
        updateCandidateMessageStyleGallery();
    }

    // 說明哪一行有錯：切到那個文字框所在的分頁並選取那一行
    function showLineError(id, lines, index, message) {
        var tabLink = $('a[href="#' + $("#" + id).closest(".tab-pane").attr("id") + '"]')[0];
        if (tabLink) {
            tabLink.click();
        }
        var start = 0;
        for (var i = 0; i < index; i++) {
            start += lines[i].length + 1;
        }
        var selectLine = function () {
            var textarea = $("#" + id)[0];
            textarea.focus();
            textarea.setSelectionRange(start, start + lines[index].length);
        };
        selectLine();
        // 對話框打開時會拿走焦點；關掉後再選一次，那一行才看得到
        WimeDialog.alert({ title: "輸入錯誤", message: message, icon: "error", close: selectLine });
        return false;
    }

    // 只檢查這次改過的文字框（沒改的不會送出）：手動編輯過的檔案有一行不合格式時，
    // 以前連只改配色都存不了
    function checkSymbolTables() {
        var lines, i;
        if (swkbChanged) {
            lines = $("#ez_symbols").val().split("\n");
            for (i = 0; i < lines.length; i++) {
                // 空行 (例如檔案結尾的換行) 新酷音會略過，不算錯誤
                if (lines[i] !== "" && !/^[A-Z][ ].{1,10}$/u.test(lines[i])) {
                    return showLineError("ez_symbols", lines, i,
                        "快速符號設定第 " + (i + 1) + " 行格式錯誤：<br><b>" + $("<div>").text(lines[i]).html() +
                        "</b><br>請使用「英文大寫 + 半形空白 + 字串」的格式，字串最多 10 個字元");
                }
            }
        }
        if (symbolsChanged) {
            lines = $("#symbols").val().split("\n");
            for (i = 0; i < lines.length; i++) {
                if (countSymbols(lines[i]) > 1 && lines[i].indexOf("=") === -1) {
                    return showLineError("symbols", lines, i,
                        "特殊符號設定第 " + (i + 1) + " 行格式錯誤：<br><b>" + $("<div>").text(lines[i]).html() +
                        "</b><br>一行只能放一個符號，或用「分類名稱=符號」的格式");
                }
                // 舊的 C 版新酷音每行最多讀 511 bytes；0.13 版沒有限制，只擋明顯異常的長度
                if (utf8ByteLength(lines[i]) > SYMBOLS_MAX_LINE_BYTES) {
                    return showLineError("symbols", lines, i,
                        "特殊符號設定第 " + (i + 1) + " 行太長：每行最多 " + SYMBOLS_MAX_LINE_BYTES +
                        " bytes，請分成兩個類別");
                }
            }
        }
        return true;
    }

    function saveConfig(callbackFunc) {
        // 設定沒有載入成功：頁面上是空的欄位，存下去會蓋掉使用者的設定
        if (!chewingConfigReady) {
            WimeDialog.alert({ title: "儲存失敗", message: "設定沒有載入，不能儲存。<br>請關閉此頁後重新開啟設定。", icon: "error" });
            return false;
        }

        if (!checkSymbolTables()) {
            return false;
        }

        // 候選窗最大寬度 300 是舊的預設值，後端只把沒有這個標記的設定檔裡的 300 換成
        // 新預設值。從設定頁存過的寬度都是使用者看過的值，之後刻意選的 300 要保留
        chewingConfig.candidateMaxWidthMigrated = true;

        var data = {
            config: chewingConfig
        };

        // Append "\n" on symbols end prevent error
        if (symbolsChanged) {
            if ($("#symbols").val().slice(-1) !== "\n") {
                $("#symbols").val($("#symbols").val() + "\n");
            }
            data.symbols = $("#symbols").val();
        }

        if (swkbChanged) {
            data.swkb = $("#ez_symbols").val();
        }

        $.ajax({
            url: CONFIG_URL,
            method: "POST",
            success: callbackFunc,
            error: function (xhr) {
                // 儲存失敗一定要讓使用者知道，否則會以為已經存好了
                var message = serverErrorMessage(xhr, "儲存設定") + "\n這次的變更尚未儲存。";
                if (!xhr || !xhr.status || xhr.status === 403) {
                    // 變更只剩這一頁還有，不能直接叫使用者關掉頁面
                    message = "儲存設定失敗：" + (xhr && xhr.status ? "設定工具的工作階段已失效。" : "無法連線到設定工具（可能已關閉）。") +
                        "\n這次的變更還沒有儲存，關掉這一頁就會不見。\n" +
                        "請先把改過的文字複製起來，再從輸入法的「設定」重新開啟。";
                }
                if (xhr && xhr.status === 500) {
                    // 設定工具寫不進設定檔（例如 config.json 正被其他程式開著）。工作階段還有效，
                    // 關掉頁面反而會丟掉這次的變更，請使用者稍後再按一次即可。
                    message = "儲存設定失敗：設定檔無法寫入（可能正被其他程式開著）。\n" +
                        "頁面上的變更還在，請稍後再按一次「套用設定」。";
                }
                WimeDialog.alert({ title: "儲存失敗", message: $("<div>").text(message).html().replace(/\n/g, "<br>"), icon: "error" });
            },
            contentType: "application/json",
            data: JSON.stringify(data),
            dataType: "json"
        });
    }

    // Update chewingConfig object with the value set by the user
    function updateConfig() {
        // Preserve settings that are not shown on the current page.
        chewingConfig = $.extend(true, {}, chewingConfig);

        // Get values from checkboxes, text, hidden and radio
        $(".container input").each(function (index, inputItem) {
            // 「測試輸入」框不是設定 (以前被存成 "test_input_text": null)
            if (!inputItem.name || inputItem.id === "test_input_text") {
                return;
            }
            switch (inputItem.type) {
                case "checkbox":
                    chewingConfig[inputItem.name] = inputItem.checked;
                    break;
                case "text":
                case "hidden":
                case "number":
                    if ($(inputItem).data("value-type") === "string") {
                        chewingConfig[inputItem.name] = inputItem.value;
                    }
                    else {
                        var number = parseInt(inputItem.value, 10);
                        // 清空的欄位 parseInt 是 NaN，存成 JSON 會變成 null，輸入法按上下鍵就出錯；
                        // 保留原本的值。超出欄位 min/max 的值 (瀏覽器不會擋) 夾回範圍內
                        if (isNaN(number)) {
                            break;
                        }
                        if (inputItem.min !== "" && number < Number(inputItem.min)) {
                            number = Number(inputItem.min);
                        }
                        if (inputItem.max !== "" && number > Number(inputItem.max)) {
                            number = Number(inputItem.max);
                        }
                        chewingConfig[inputItem.name] = number;
                    }
                    break;
                case "radio":
                    if (inputItem.checked === true) {
                        chewingConfig[inputItem.name] = parseInt(inputItem.value, 10);
                    }
                    break;
            }
        });

        // Get values from select
        $(".container select").each(function (index, selectItem) {
            if (selectItem.value) {
                if ($(selectItem).data("value-type") === "string") {
                    chewingConfig[selectItem.name] = selectItem.value;
                }
                else {
                    chewingConfig[selectItem.name] = parseInt(selectItem.value, 10);
                }
            }
        });

        if (chewingConfig.candidateTheme) {
            chewingConfig.candidateColors = {};
        }
    }

    // 點配色、訊息樣式的卡片：.val() 不會觸發 change，以前改了也不算「尚未儲存」，
    // 關掉頁面就沒了
    function selectCard(fieldId, value) {
        var field = $("#" + fieldId);
        if (field.val() !== String(value)) {
            field.val(value).trigger("change");
        }
    }

    // Initialize UI
    function initializeUI() {
        // Setup checkbox and text values
        $(".container input").each(function () {
            switch ($(this).attr("type")) {
                case "checkbox":
                    $(this).prop("checked", chewingConfig[$(this).attr("id")]);
                    break;
                case "text":
                case "number":
                    $(this).val(chewingConfig[$(this).attr("id")]);
                    break;
            }
        });

        // Setup select options and values
        var selectOptions = {
            switchLangWithWhichShift: ["左右兩邊都使用", "僅使用左 Shift", "僅使用右 Shift"],
            upDownAction: ["移動游標選字", "在選字時翻頁"],
            leftRightAction: ["移動游標選字（循環）", "在選字時翻頁"],
            spaceKeyAction: {
                1: "叫出候選窗",
                0: "輸出空白"
            },
            spaceKeyCandidatesAction: {
                1: "移動游標（循環）",
                0: "翻頁"
            },
            selKeyType: ["1234567890", "asdfghjkl;", "asdfzxcv89", "asdfjkl789", "aoeuhtn789", "1234qweras"],
            addPhraseForward: ["後方的詞", "前方的詞"]
        };

        $.each(selectOptions, function (id, options) {
            $.each(options, function (value, optionName) {
                $("#" + id).append('<option value="' + value + '">' + optionName + "</option>");
                if (value == chewingConfig[id]) {
                    $("#" + id + " option:last-child").prop("selected", true);
                }
            });
        });

        initializeCandidateWindowSettings();

        // Setup switchLangWithWhichShift's default disabled property
        $("#switchLangWithWhichShift").prop("disabled", !chewingConfig["switchLangWithShift"]);

        // Bind Bootstrap (selects are native <select class="custom-select">, like the Dayi settings UI)
        $('[data-toggle="popover"]').popover();

        // When switchLangWithShift's value changed, update switchLangWithWhichShift's disabled property
        $("#switchLangWithShift").on("click", function () {
            $("#switchLangWithWhichShift").prop("disabled", !this.checked);
        });

        // Bind shift action event
        $("#switchLangWithShift").on("click", function () {
            if (this.checked) {
                $("#shiftMoveCursor").prop("checked", false);
            }
        });
        $("#shiftMoveCursor").on("click", function () {
            if (this.checked) {
                $("#switchLangWithShift").prop("checked", false);
                $("#switchLangWithWhichShift").prop("disabled", true);
            }
        });

        // 「中文模式下按住 Shift 快速輸入符號」開著時 Shift＋字母一律輸出簡易符號，
        // 「按住 Shift：輸出英文大寫字母」沒有作用（輸入法只在快速符號關著時看它），
        // 以前勾不勾都一樣、也看不出原因。停用的核取方塊照樣存回原本的值
        function updateUpperCaseWithShift() {
            $("#upperCaseWithShift").prop("disabled", $("#easySymbolsWithShift").prop("checked"));
        }
        updateUpperCaseWithShift();
        $("#easySymbolsWithShift").on("click", updateUpperCaseWithShift);

        renderCandidateThemeGallery();
        renderCandidateKeyStyleGallery();
        renderCandidateMessageStyleGallery();
        updateCandidateAppearanceGalleries();
        $(".candidate-window-settings input, .candidate-window-settings select").on("change keyup", updateCandidateAppearanceGalleries);
        $("#selKeyType").on("change", updateCandidateAppearanceGalleries);
        $("#candidateThemeGrid").on("click", ".candidate-theme-card", function () {
            selectCard("candidateTheme", $(this).data("theme"));
        });
        $("#candidateKeyStyleGrid").on("click", ".candidate-style-card", function () {
            selectCard("candidateKeyStyle", $(this).data("style"));
        });
        $("#candidateMessageStyleGrid").on("click", ".candidate-message-style-card", function () {
            selectCard("candidateMessageStyle", $(this).data("style"));
        });

        // Setup keybord page
        var keyboardNames = [
            ["預設", "default-chewing"],
            ["許氏鍵盤", "hsu"],
            ["IBM", "ibm"],
            ["精業", "jingye"],
            ["倚天 41 鍵", "et41"],
            ["倚天 26 鍵", "et26"],
            ["DVORAK", "dvorak-chewing"],
            ["DVORAK 許氏鍵盤", "dvorak-hsu"],
            ["大千 26 鍵", "dacian26"],
            ["漢語拼音", "pinyin"],
            ["台灣華語羅馬拼音", "pinyin"],
            ["注音二式", "pinyin"],
            ["CARPALX", "carpalx"]
        ];

        var item = '<img id="keyboard_layouts" src="images\\keyborad_layouts\\pinyin.png" alt="pinyin">';

        for (var i = 0; i < keyboardNames.length; ++i) {
            var id = "kb" + i;
            var name = keyboardNames[i][0];
            var layout = keyboardNames[i][1];
            item +=
                '<div class="custom-control custom-radio">' +
                '<input class="custom-control-input" type="radio" id="' +
                id +
                '" name="keyboardLayout" value="' +
                i +
                '" data-layout="' +
                layout +
                '">' +
                '<label class="custom-control-label" for="' +
                id +
                '">' +
                name +
                "</label><br>" +
                "</div>";
        }
        $("#keyboard_tab").html(item);

        // Checked keyboard layout radio
        var checkedKetboardLayoutRadio = $("#kb" + chewingConfig.keyboardLayout);
        checkedKetboardLayoutRadio.prop("checked", true);
        $("#keyboard_layouts").prop("src", "images/keyborad_layouts/" + checkedKetboardLayoutRadio.data("layout") + ".png");
        $("#keyboard_layouts").prop("alt", checkedKetboardLayoutRadio.data("layout"));

        // Bind change keyboard_layouts event
        $("#keyboard_tab input:radio").on("click", function () {
            var layout_file_name = $(this).data("layout");
            $("#keyboard_layouts").fadeOut(200, function () {
                $("#keyboard_layouts").prop("src", "images/keyborad_layouts/" + layout_file_name + ".png");
                $("#keyboard_layouts").prop("alt", layout_file_name);
            });

            $("#keyboard_layouts").fadeIn(200);
        });
    }

    function appendOptions(select, options, selectedValue) {
        var hasSelection = false;
        select.empty();

        $.each(options, function (value, optionName) {
            var itemValue = Array.isArray(options) ? optionName : value;
            var option = $("<option>").attr("value", itemValue).text(optionName);
            if (itemValue == selectedValue) {
                option.prop("selected", true);
                hasSelection = true;
            }
            select.append(option);
        });

        if (!hasSelection) {
            select.children().first().prop("selected", true);
        }
    }

    function setCandidateNumber(id, fallback) {
        var value = parseInt(chewingConfig[id], 10);
        $("#" + id).val(isNaN(value) ? fallback : value);
    }

    function initializeCandidateWindowSettings() {
        appendOptions($("#candidateTheme"), candidateThemeLabels, chewingConfig.candidateTheme || "System");
        $("#candidateKeyStyle").val(chewingConfig.candidateKeyStyle || "word-first");
        $("#candidateMessageStyle").val(chewingConfig.candidateMessageStyle || "badge");

        $("#candidateStableWidth").prop("checked", !!chewingConfig.candidateStableWidth);
        $("#candidateEdgeAvoidance").prop("checked", !!chewingConfig.candidateEdgeAvoidance);
        $("#candidateWrapToMaxWidth").prop("checked", !!chewingConfig.candidateWrapToMaxWidth);
        setCandidateNumber("candidatePerRow", 6);
        setCandidateNumber("fontSize", 16);
        setCandidateNumber("candidateMinWidth", 286);
        setCandidateNumber("candidateMaxWidth", 340);

        var selPositionModes = ["跟隨游標", "螢幕下緣置中"];
        var candidatePositionMode = $("#candidatePositionMode");
        for (var i = 0; i < selPositionModes.length; ++i) {
            candidatePositionMode.append('<option value="' + i + '">' + selPositionModes[i] + '</option>');
        }
        candidatePositionMode.children().eq(chewingConfig.candidatePositionMode || 0).prop("selected", true);
        setCandidateNumber("candidateOpacity", 100);
    }

    // workaround the same origin policy of IE.
    // http://stackoverflow.com/questions/7852225/is-it-safe-to-use-support-cors-true-in-jquery
    $.support.cors = true;

    // Show PIME version number
    $("#version").load(VERSION_URL);

    // Setup UI
    $("#symbols").on("change", function () {
        symbolsChanged = true;
    });

    $("#ez_symbols").on("change", function () {
        swkbChanged = true;
    });

    // 未儲存變更提示（chewingConfigReady 於初始化填值後才設為 true）
    var chewingConfigReady = false;
    function chewingMarkUnsaved() {
        if (chewingConfigReady) {
            $("#unsavedHint").show();
        }
    }
    // input：文字框打字當下就算，不用等離開文字框
    $("body").on("change input", "input:not(#test_input_text), select, textarea", chewingMarkUnsaved);

    // OK button
    $("#ok").on("click", function () {
        updateConfig(); // update the config based on the state of UI elements
        saveConfig(function () {
            $("#unsavedHint").hide();
            WimeDialog.alert({ title: "已儲存", message: "設定已套用。", icon: "success" });
        });
        return false;
    });

    // Load configurations and update the UI accordingly
    loadConfig();

    // Keep the server alive every 20 second
    setInterval(function () {
        $.ajax({
            url: KEEP_ALIVE_URL + "?" + Date.now()
        });
    }, 20 * 1000);

    // Bind test input auto select
    $("#test_input").on("shown.bs.modal", function () {
        $("#test_input_text").val("").select();
    });

    installNativeTabsFallback();
    bindTabsFallback();

    // 備份、檢查更新等頁面的選單連到 config_tool.html#分頁：直接打開那一頁
    var hash = window.location ? window.location.hash : "";
    var link = /^#\w+$/.test(hash || "") ? $('#chewingSidebar a[href="' + hash + '"]')[0] : null;
    if (link) {
        window.history.replaceState(null, "", window.location.pathname);
        link.click();
        window.scrollTo(0, 0);
    }

    return false;
});

// 有尚未儲存的變更時，關閉或重新整理分頁前先讓瀏覽器問一聲（以前直接關掉就沒了）
// (the tests run this file in node, whose window stub has no addEventListener)
if (typeof window !== "undefined" && typeof window.addEventListener === "function") window.addEventListener("beforeunload", function (event) {
    if ($("#unsavedHint").is(":visible")) {
        event.preventDefault();
        event.returnValue = "";
    }
});
