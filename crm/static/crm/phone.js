(() => {
    const digitCount = (value) => value.replace(/[^0-9]/g, "").length;

    function phoneText(digits) {
        let text = "+7";
        if (digits.length > 0) text += " (" + digits.slice(0, 3);
        if (digits.length > 3) text += ") " + digits.slice(3, 6);
        if (digits.length > 6) text += "-" + digits.slice(6, 8);
        if (digits.length > 8) text += "-" + digits.slice(8, 10);
        return text;
    }

    function maskPhone(input, event) {
        const value = input.value.trimStart();
        if (!value || !/^\+?[0-9()\s\-‑–]*$/.test(value)) return;
        const digits = value.replace(/[^0-9]/g, "");
        const startsWithCountry = value.startsWith("+7") ||
            (!value.startsWith("+") && /^[78]/.test(value) &&
                (digits.length === 11 || digits.length === 1 && event.inputType === "insertText"));
        if (!digits || value.startsWith("+") && !startsWithCountry) return;
        const nationalDigits = startsWithCountry ? digits.slice(1) : digits;
        if (nationalDigits.length > 10) return;

        const displayed = phoneText(nationalDigits);
        if (input.value === displayed) return;
        const caret = input.selectionStart;
        const atEnd = caret === null || caret === input.value.length;
        const digitsBeforeCaret = digitCount(input.value.slice(0, caret)) + (startsWithCountry ? 0 : 1);
        input.value = displayed;
        if (atEnd) return;

        let index = 0;
        let digitsSeen = 0;
        while (index < displayed.length && digitsSeen < digitsBeforeCaret) {
            if (/[0-9]/.test(displayed[index])) digitsSeen++;
            index++;
        }
        input.setSelectionRange(index, index);
    }

    for (const input of document.querySelectorAll("[data-phone-mask]")) {
        input.addEventListener("input", (event) => maskPhone(input, event));
    }
})();
