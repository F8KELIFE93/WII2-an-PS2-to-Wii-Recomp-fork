include $(DEVKITPPC)/wii_rules

boot.dol: main.c
	$(CC) -O2 -Wall $(MACHDEP) -I$(LIBOGC_INC) main.c -o menu.elf $(MACHDEP) -L$(LIBOGC_LIB) -lwiiuse -lbte -logc -lm
	elf2dol menu.elf boot.dol
