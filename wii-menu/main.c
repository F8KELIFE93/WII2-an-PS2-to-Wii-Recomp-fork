#include <stdio.h>
#include <stdlib.h>
#include <gccore.h>
#include <wiiuse/wpad.h>

static const char *jeux[] = { "Gran Turismo 3 A-Spec", "Tekken 4" };
#define NB_JEUX 2

int main(void) {
    VIDEO_Init();
    WPAD_Init();
    GXRModeObj *mode = VIDEO_GetPreferredMode(NULL);
    void *fb = MEM_K0_TO_K1(SYS_AllocateFramebuffer(mode));
    console_init(fb, 20, 20, mode->fbWidth, mode->xfbHeight,
                 mode->fbWidth * VI_DISPLAY_PIX_SZ);
    VIDEO_Configure(mode);
    VIDEO_SetNextFramebuffer(fb);
    VIDEO_SetBlack(FALSE);
    VIDEO_Flush();
    VIDEO_WaitVSync();
    if (mode->viTVMode & VI_NON_INTERLACE) VIDEO_WaitVSync();

    int choix = 0, redessiner = 1;
    const char *message = "";

    while (SYS_MainLoop()) {
        WPAD_ScanPads();
        u32 b = WPAD_ButtonsDown(0);
        if (b & WPAD_BUTTON_HOME) break;
        if (b & WPAD_BUTTON_UP)   { choix = (choix + NB_JEUX - 1) % NB_JEUX; message = ""; redessiner = 1; }
        if (b & WPAD_BUTTON_DOWN) { choix = (choix + 1) % NB_JEUX; message = ""; redessiner = 1; }
        if (b & WPAD_BUTTON_A)    { message = "Pas encore converti."; redessiner = 1; }

        if (redessiner) {
            printf("\x1b[2J\x1b[2;0H");
            printf("  === WII2 ===\n\n");
            for (int i = 0; i < NB_JEUX; i++)
                printf("  %s %s\n", i == choix ? ">" : " ", jeux[i]);
            printf("\n  %s\n\n  Haut/Bas : choisir  A : lancer  HOME : quitter\n", message);
            redessiner = 0;
        }
        VIDEO_WaitVSync();
    }
    return 0;
}
